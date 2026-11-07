"""§17i, 17l, 17m: `run --bunching` end to end, edges, and the rendered block.

GitHub is faked at the transport (canned raw payloads, fetches counted per PR), as
in tests/glue. The cohort comes from `run.search_pr_numbers` (the created-range
search); the pre-window PRs active in the window come from an invented seam,
`run.search_active_pr_numbers` (TODO: fixture pattern -- the real discovery query
for "created before the window, active inside it" is an architecture decision).
"""

import json
import re

import pytest

from retroscope import render, run, tiers
from retroscope.bunching import compute_bunching
from retroscope.config import load_config
from retroscope.rawstore import RawStore
from retroscope.transports.errors import ForgeError

from _bunching import NOT_BUILT, WINDOW, empty_block, pr, rc, z

pytestmark = pytest.mark.bunching
xfail = pytest.mark.xfail(reason=NOT_BUILT, strict=True)

OCT = "2026-10-01..2026-10-31"


# ── canned raw GitHub payloads ──────────────────────────────────────────────
def _raw(number, created, merged_at=None, comments=(), reviews=()):
    state = "closed" if merged_at else "open"
    who = lambda login: {"login": login, "type": "User"}
    return {
        "metadata": {"number": number, "user": who("author"), "state": state,
                     "merged": bool(merged_at), "created_at": created,
                     "merged_at": merged_at, "closed_at": merged_at,
                     "requested_reviewers": [], "additions": 40, "deletions": 20,
                     "changed_files": 1, "title": f"fix {number}",
                     "base": {"ref": "main"}, "labels": []},
        "activity": {"reviews": [{"user": who(u), "state": "APPROVED", "submitted_at": t}
                                 for u, t in reviews],
                     "timeline": [{"event": "ready_for_review", "created_at": created}]},
        "diffstat": {"files": [{"filename": "a.py", "additions": 40, "deletions": 20}]},
        "comments": {"review_comments": [], "issue_comments": [
            {"id": number * 100 + i, "user": who(u), "body": "x" * 80,
             "created_at": t, "updated_at": t} for i, (u, t) in enumerate(comments)]},
    }


PRS = {
    # cohort (created in October)
    1: _raw(1, z(5, 8), merged_at=z(8, 14), comments=[("rev", z(6))],
            reviews=[("rev", z(7))]),
    2: _raw(2, z(12, 8), comments=[("rev", z(13))]),                       # open
    # pre-window, active in October
    90: _raw(90, "2026-09-20T08:00:00Z", merged_at=z(2, 10),
             reviews=[("rev", z(1, 9))]),
    91: _raw(91, "2026-09-25T08:00:00Z", comments=[("rev", z(14))]),       # open
    # created before Sep 15, active in October
    95: _raw(95, "2026-09-01T08:00:00Z", merged_at=z(9, 10),
             reviews=[("rev", z(7, 9))]),
}


class _FakeGitHub:
    def __init__(self, prs, fail=None):
        self.prs, self.calls, self.fail = prs, [], fail or {}

    def transport(self, owner, repo, pr, token=None, timeout=None):
        fake = self

        class T:
            def fetch(self, resource):
                fake.calls.append(pr)
                if pr in fake.fail:
                    raise fake.fail[pr]
                return fake.prs[pr][resource]
        return T()


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    monkeypatch.setattr(run, "_now_iso", lambda: "2026-11-07T12:00:00Z")
    return tmp_path


def _wire(monkeypatch, fake, cohort, pre_window):
    monkeypatch.setattr(run, "GitHubTransport", fake.transport)
    monkeypatch.setattr(run, "search_pr_numbers", lambda *a, **k: list(cohort))
    # TODO: fixture pattern -- invented seam for the pre-window discovery query
    monkeypatch.setattr(run, "search_active_pr_numbers",
                        pre_window if callable(pre_window)
                        else (lambda *a, **k: list(pre_window)), raising=False)


def _run(home, *argv, command="run", window=OCT):
    out = home / f"out-{len(list(home.glob('out-*')))}.json"
    rc_ = run.main([command, "o/r", "--created", window, "--out", str(out), *argv])
    return rc_, (json.loads(out.read_text()) if out.exists() else None)


# ── 17i opt-in ──────────────────────────────────────────────────────────────
def test_plain_run_has_no_bunching_and_no_pre_window_fetch(monkeypatch, home):
    # guard on current behaviour: must keep holding once --bunching exists
    def never(*a, **k):
        raise AssertionError("pre-window search without --bunching")
    fake = _FakeGitHub(PRS)
    _wire(monkeypatch, fake, [1, 2], never)
    code, payload = _run(home)
    assert code == 0
    assert "bunching" not in payload
    assert set(fake.calls) == {1, 2}


@xfail
def test_bunching_run_adds_block_and_fetches_pre_window(monkeypatch, home):
    fake = _FakeGitHub(PRS)
    _wire(monkeypatch, fake, [1, 2], [90, 91])
    code, payload = _run(home, "--bunching")
    assert code == 0
    assert set(fake.calls) == {1, 2, 90, 91}
    b = payload["bunching"]
    assert b["window"]["from"] == "2026-10-01"
    days = {r["day"]: r for r in b["human"]["weekdays"]}
    assert days["thu"]["reviewer"]["approval_events"] == 1      # PR 90, Oct 1
    assert days["wed"]["reviewer"]["comments"] == 1             # PR 91, Oct 14
    assert days["fri"]["merges"] == 1                           # PR 90, Oct 2


@xfail
def test_plain_then_bunching_fetches_only_pre_window_and_open(monkeypatch, home):
    _wire(monkeypatch, _FakeGitHub(PRS), [1, 2], [90, 91])
    _run(home)
    fake = _FakeGitHub(PRS)
    _wire(monkeypatch, fake, [1, 2], [90, 91])
    assert _run(home, "--bunching")[0] == 0
    assert set(fake.calls) == {2, 90, 91}                      # cohort PR 1 from cache


@xfail
def test_repeated_bunching_run_refetches_only_open_prs(monkeypatch, home):
    _wire(monkeypatch, _FakeGitHub(PRS), [1, 2], [90, 91])
    first = _run(home, "--bunching")[1]["bunching"]
    fake = _FakeGitHub(PRS)
    _wire(monkeypatch, fake, [1, 2], [90, 91])
    second = _run(home, "--bunching")[1]["bunching"]
    assert set(fake.calls) == {2, 91}
    assert second == first


@xfail
def test_settled_pre_window_pr_cached_whole(monkeypatch, home):
    _wire(monkeypatch, _FakeGitHub(PRS), [1, 2], [90, 91])
    _run(home, "--bunching")
    env = RawStore(home / "records").load("github", "o", "r", 90)
    assert env is not None
    assert "since" not in env                                   # whole, not narrowed
    assert env["resources"]["metadata"]["number"] == 90


@xfail
def test_widened_window_fetches_only_uncached(monkeypatch, home):
    _wire(monkeypatch, _FakeGitHub(PRS), [1, 2], [90, 91])
    _run(home, "--bunching")
    fake = _FakeGitHub(PRS)
    _wire(monkeypatch, fake, [90, 91, 1, 2], [95])
    assert _run(home, "--bunching", window="2026-09-15..2026-10-31")[0] == 0
    assert set(fake.calls) == {2, 91, 95}


@xfail
def test_no_cache_fetches_everything_saves_nothing_same_block(monkeypatch, home):
    _wire(monkeypatch, _FakeGitHub(PRS), [1, 2], [90, 91])
    cached = _run(home, "--bunching")[1]["bunching"]
    fake = _FakeGitHub(PRS)
    _wire(monkeypatch, fake, [1, 2], [90, 91])
    (home / "records").rename(home / "records-before")
    uncached = _run(home, "--bunching", "--no-cache")[1]["bunching"]
    assert set(fake.calls) == {1, 2, 90, 91}
    assert not (home / "records").exists()
    assert uncached == cached


@xfail
def test_offline_rebuild_matches_the_fetching_run(monkeypatch, home):
    fake = _FakeGitHub(PRS)
    _wire(monkeypatch, fake, [1], [90])                         # settled PRs only
    fetched = _run(home, "--bunching")[1]["bunching"]

    def offline(*a, **k):
        raise AssertionError("analyse must not touch the network")
    monkeypatch.setattr(run, "GitHubTransport", offline)
    monkeypatch.setattr(run, "search_pr_numbers", offline)
    monkeypatch.setattr(run, "search_active_pr_numbers", offline, raising=False)
    code, payload = _run(home, "--bunching", command="analyse")
    assert code == 0
    assert payload["bunching"] == fetched


# ── 17l edges ───────────────────────────────────────────────────────────────
@xfail
def test_empty_window_block_all_zeros(monkeypatch, home):
    _wire(monkeypatch, _FakeGitHub(PRS), [], [])
    code, payload = _run(home, "--bunching")
    assert code == 0
    assert payload["bunching"] == empty_block()


@xfail
def test_bitbucket_marks_follow_through_approximate():
    rec = pr(1, z(5, 8), comments=[rc("a", z(5, 10))])
    # TODO: fixture pattern -- `forge=` on compute_bunching is invented; architecture
    # may read the forge off the records instead
    assert compute_bunching([rec], WINDOW, forge="bitbucket")["follow_through_approximate"]
    assert not compute_bunching([rec], WINDOW, forge="github")["follow_through_approximate"]


@xfail
def test_release_day_without_bunching_accepted_and_unused(monkeypatch, home):
    (home / "conf.toml").write_text('release_day = "thurs"\n')
    _wire(monkeypatch, _FakeGitHub(PRS), [1, 2], [])
    code, payload = _run(home, "--config", str(home / "conf.toml"))
    assert code == 0
    assert "bunching" not in payload
    assert load_config({"release_day": "thurs"}).release_day == "thu"


@xfail
@pytest.mark.parametrize("toml, names", [
    ('release_day = "funday"\n', "(?is)monday.*sunday"),
    ('timezone = "SAST"\n', "(?i)IANA"),
])
def test_bad_bunching_config_refused_before_any_fetch(monkeypatch, home, capsys,
                                                      toml, names):
    (home / "conf.toml").write_text(toml)
    fake = _FakeGitHub(PRS)
    _wire(monkeypatch, fake, [1, 2], [90])
    with pytest.raises(SystemExit) as exc:
        run.main(["run", "o/r", "--created", OCT, "--config", str(home / "conf.toml")])
    assert exc.value.code == 2
    assert re.search(names, capsys.readouterr().err)
    assert fake.calls == []


@xfail
def test_tier_three_has_no_per_reviewer_bunching(monkeypatch, home):
    _wire(monkeypatch, _FakeGitHub(PRS), [1, 2], [90, 91])
    tier1 = _run(home, "--bunching")[1]["bunching"]
    _wire(monkeypatch, _FakeGitHub(PRS), [1, 2], [90, 91])
    tier3 = _run(home, "--bunching", "--tier", "3", "--named")[1]["bunching"]
    assert tier3 == tier1
    assert "rev" not in json.dumps(tier3)


@xfail
def test_tier_one_projection_keeps_bunching():
    payload = {"summary": {"n_prs": 0}, "bunching": empty_block()}
    assert tiers.project(payload, 1)["bunching"] == empty_block()


@xfail
def test_pre_window_over_search_cap_refused_before_fetching(monkeypatch, home, capsys):
    def capped(*a, **k):
        raise ForgeError("o/r: 1400 PRs active 2026-10-01..2026-10-31 created before "
                         "the window, over the search cap of 1000; narrow the window")
    fake = _FakeGitHub(PRS)
    _wire(monkeypatch, fake, [1, 2], capped)
    code, _ = _run(home, "--bunching")
    assert code == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert "narrow the window" in err[-1]
    assert not {90, 91} & set(fake.calls)


@xfail
def test_rate_limit_in_pre_window_fetch_aborts_one_line_keeps_cache(monkeypatch, home,
                                                                    capsys):
    fake = _FakeGitHub(PRS, fail={91: ForgeError("GitHub rate limit hit")})
    _wire(monkeypatch, fake, [1, 2], [90, 91])
    code, _ = _run(home, "--bunching")
    assert code == 1
    last = capsys.readouterr().err.strip().splitlines()[-1]
    assert last.startswith("retroscope: aborted:") and "rate limit" in last
    assert RawStore(home / "records").load("github", "o", "r", 90) is not None


@xfail
def test_pre_window_404_skipped_and_counted(monkeypatch, home):
    fake = _FakeGitHub(PRS, fail={91: LookupError("GitHub 404 for .../pulls/91")})
    _wire(monkeypatch, fake, [1, 2], [90, 91])
    code, payload = _run(home, "--bunching")
    assert code == 0
    assert payload["bunching"]["pre_window_skipped"] == 1
    days = {r["day"]: r for r in payload["bunching"]["human"]["weekdays"]}
    assert days["wed"]["reviewer"]["comments"] == 0             # PR 91's comment gone


# ── 17m readable report ─────────────────────────────────────────────────────
def _section_text(html):
    """The rendered bunching section, tags stripped, whitespace collapsed."""
    start = html.find("Review bunching")
    assert start >= 0, "no bunching section"
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html[start:]))


# TODO: fixture pattern -- the heading texts below are the harness's placeholders;
# the renderer settles the real wording, and these markers move with it
ORDER = ["Review bunching", "timezone", "Reviewer", "Effort",
         "Wait by opening weekday", "Approval", "Bot-authored"]


@xfail
def test_rendered_block_in_reading_order():
    text = _section_text(render.render_html({"summary": {}, "bunching": empty_block()}))
    positions = [text.find(m) for m in ORDER]
    assert all(p >= 0 for p in positions), dict(zip(ORDER, positions))
    assert positions == sorted(positions)


@xfail
def test_rendered_weekdays_mon_to_sun():
    text = _section_text(render.render_html({"summary": {}, "bunching": empty_block()}))
    reviewer = text[text.find("Reviewer"):text.find("Effort")]
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    positions = [reviewer.find(d) for d in days]
    assert all(p >= 0 for p in positions) and positions == sorted(positions)


@xfail
def test_rendered_release_column_only_with_release_day():
    block = empty_block(release_day="thu", release_day_source="config")
    for r in block["human"]["weekdays"]:
        r["release_offset"] = {"mon": "R-3", "tue": "R-2", "wed": "R-1", "thu": "R0",
                               "fri": "R+1", "sat": "R+2", "sun": "R+3"}[r["day"]]
    with_day = _section_text(render.render_html({"summary": {}, "bunching": block}))
    without = _section_text(render.render_html({"summary": {}, "bunching": empty_block()}))
    assert "R-3" in with_day and "R0" in with_day
    assert "R-3" not in without
    assert re.search(r"(?i)release[ _]day:? none", without)


@xfail
def test_rendered_two_by_two_lists_pr_numbers():
    block = empty_block()
    am = block["human"]["approval_merge"]
    am.update(unapproved_merged=2, merge_rate=1.0)
    am["prs"]["unapproved_merged"] = ["17", "42"]
    text = _section_text(render.render_html({"summary": {}, "bunching": block}))
    approval = text[text.find("Approval"):text.find("Bot-authored")]
    assert "17" in approval and "42" in approval
    assert re.search(r"(?i)merge rate", approval)


# === SPEC GAPS ===
# pre-window discovery: 17g/17i say "pre-window PRs active in the window" but not how
#   they are found (GitHub search `updated:` overshoots: an update can be a label or a
#   bot comment). The seam `run.search_active_pr_numbers` is invented.
# test_offline_rebuild_matches_the_fetching_run: analyse must know which cached PRs
#   are pre-window and active; whether it scans the cache by event dates or reads a
#   list pinned by the fetching run is unspecified.
# test_no_cache_fetches_everything_saves_nothing_same_block: "same report" read as the
#   same bunching block; the rest of the payload carries run-specific coded ids.
# test_pre_window_404_skipped_and_counted: 17l says "recorded in fetch_errors"; for a
#   metadata 404 the runner skips the PR before any fetch_errors exist, so the harness
#   asserts only the skip count and the stderr skip line is left to the runner.
# test_rate_limit_in_pre_window_fetch_aborts_one_line_keeps_cache: the order of the
#   cohort and pre-window fetches is not specified; the test needs PR 90 fetched
#   before PR 91, i.e. pre-window PRs fetched in the order the search returned them.
# test_tier_three_has_no_per_reviewer_bunching: the block is identical at every tier;
#   17l says only "no per-reviewer breakdown".
# rendering: section headings, the R-n column header and how "release_day: none"
#   reads are placeholders (see ORDER); 17m fixes the order, not the wording.
# test_bitbucket_marks_follow_through_approximate: one block-level flag for both
#   follow-through and rework_after_gap; per-field flags would also satisfy 17l.
