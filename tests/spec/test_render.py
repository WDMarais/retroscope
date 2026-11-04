"""§7a Static HTML report — `render.render_html(aggregate, manifest)`.

One self-contained page over a saved run's tier-1 blocks only: no per-person rows,
no scripts or fetches, every value escaped, durations from the Kaplan–Meier
estimate ("not reached" rather than a stand-in number), small lens groups marked,
lens buckets ordered by size. Integration-first: records → compute → aggregate →
model_dump → render, over a --named-style payload (real logins) so a leak shows.
"""

import copy
import re

import pytest

from retroscope import aggregate as agg
from retroscope import render
from retroscope.metrics import compute_pr_metrics
from retroscope.records import ForgeRecord

from _builders import (neutral_record, comment, approval, push, reviewer, state_change,
                       cfg, at)

pytestmark = pytest.mark.render

HOSTILE = "<script>alert(1)</script>"
PEOPLE = ("alice", "bob", "carol", "ci[bot]")
CONFIG = cfg(bots={"force_bot": ["ci[bot]"], "force_human": []},
             lenses={"series": {"value": "target_branch"}})


def _pr(id, author, reviewers, target_branch):
    comments, activity = [], [push(author, at(hours=1))]
    for i, r in enumerate(reviewers):
        comments.append(comment(int(id) * 10 + i, r, at(hours=2 + i)))
        activity.append(approval(r, at(hours=4 + i)))
    comments.append(comment(int(id) * 10 + 9, "ci[bot]", at(hours=1), is_bot=True))
    activity.append(state_change("MERGED", at(hours=10 + int(id))))
    return ForgeRecord.model_validate(neutral_record(
        id=id, author=author, repo="o/r", merged_on=at(hours=10 + int(id)),
        target_branch=target_branch, reviewers=[reviewer(r) for r in reviewers],
        comments=comments, activity=activity))


def _named():
    """12 PRs on 18.0 (one bucket past LOW_N) + 2 on a hostile branch name (LOW_N)."""
    trio = [("alice", ["bob", "carol"]), ("bob", ["alice", "carol"]),
            ("carol", ["alice", "bob"])]
    recs = [_pr(str(i), *trio[i % 3], "18.0") for i in range(1, 13)]
    recs += [_pr(str(i), *trio[i % 3], HOSTILE) for i in (13, 14)]
    return agg.aggregate([compute_pr_metrics(r, CONFIG) for r in recs],
                         CONFIG).model_dump(mode="json")


MANIFEST = {"command": "analyse", "label": "q2-test",
            "cohort": {"o/r": list(range(1, 15))},
            "snapshot": {"earliest": "2026-06-10T00:00:00Z", "latest": "2026-06-12T00:00:00Z"},
            "retroscope_commit": "abc1234",
            "options": {"created": ["2026-04-01", "2026-06-30"], "identities": "named"}}


def _text(page):
    """Visible text, roughly: tags stripped, entities left as written."""
    return re.sub(r"<[^>]+>", " ", page)


def test_fixture_has_people_a_low_n_bucket_and_a_hostile_label():
    named = _named()
    assert named["by_reviewer"] and named["scrutiny"] and named["prs"]
    buckets = named["by_lens"]["series"]
    assert buckets["18.0"]["summary"]["n_prs"] == 12
    assert any(w["code"] == "LOW_N" for w in buckets[HOSTILE]["warnings"])


def test_no_identity_reaches_the_page_even_from_a_named_run():
    page = render.render_html(_named(), MANIFEST)
    assert not [p for p in PEOPLE if p in page]


def test_page_only_reads_tier_one_blocks():
    """Blanking every per-person block changes nothing on the page."""
    named = _named()
    blanked = copy.deepcopy(named)
    for field in ("by_reviewer", "by_author", "bot_engagement", "prs", "seeder_feeder",
                  "head_to_head", "scrutiny"):
        blanked[field] = []
    assert render.render_html(named, MANIFEST) == render.render_html(blanked, MANIFEST)


def test_self_contained_no_scripts_no_fetches():
    page = render.render_html(_named(), MANIFEST)
    assert page.lstrip().lower().startswith("<!doctype html>")
    assert "<script" not in page.lower()
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", page, re.I)
    assert "@import" not in page and "url(" not in page
    assert "prefers-color-scheme: dark" in page


def test_hostile_label_is_escaped_text():
    page = render.render_html(_named(), MANIFEST)
    assert HOSTILE not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page


def test_every_lens_label_appears_with_its_n():
    page = _text(render.render_html(_named(), MANIFEST))
    assert re.search(r"18\.0\s+12\b", page)
    assert re.search(r"&lt;script&gt;alert\(1\)&lt;/script&gt;\s+2\b", page)


def test_low_n_bucket_is_marked_not_hidden():
    page = render.render_html(_named(), MANIFEST)
    assert "n&lt;10" in page or "n<10" in _text(page)


def test_lens_buckets_ordered_by_size_not_latency():
    named = _named()
    # make the small bucket the fastest by far — it must still come second
    for s in named["by_lens"]["series"][HOSTILE]["survival"].values():
        if s.get("median") is not None:
            s["median"] = 0.01
    page = _text(render.render_html(named, MANIFEST))
    assert page.index("18.0 ") < page.index("&lt;script&gt;")


def test_unreached_estimate_says_not_reached_never_a_number():
    named = _named()
    q = named["survival"]["queue_hours"]
    q.update(median=None, median_reached=False, p90=None, p90_reached=False)
    page = _text(render.render_html(named, MANIFEST))
    row = re.search(r"First comment.{0,200}", page, re.S).group(0)
    assert "not reached" in row


def test_header_carries_provenance_from_the_manifest():
    page = _text(render.render_html(_named(), MANIFEST))
    for bit in ("q2-test", "o/r", "2026-04-01", "2026-06-30", "abc1234", "named"):
        assert bit in page, bit


def test_renders_without_a_manifest():
    page = render.render_html(_named(), None)
    assert "<svg" in page                       # still a full report, just no provenance


def test_warnings_are_shown_in_plain_words():
    named = _named()
    named["warnings"].append({"code": "HIGH_CENSORED", "stat": "queue_hours",
                              "message": "queue_hours: over 30% censored", "check": []})
    assert "over 30% censored" in render.render_html(named, MANIFEST)


# ── size bands are defined on the page, from the run's own config ──────────
SIZED = cfg(bots={"force_bot": ["ci[bot]"], "force_human": []},
            lenses={"size": {"value": "size_band"}})


def test_size_bands_are_defined_with_the_default_thresholds():
    page = _text(render.render_html(_named(), MANIFEST))
    assert "lines added + removed" in page
    for band in ("0–50", "51–150", "151–300", "301–600", "601–1,200", "1,201+"):
        assert band in page, band


def test_size_bands_follow_the_runs_configured_thresholds():
    manifest = copy.deepcopy(MANIFEST)
    manifest["config"] = {"size_bands": [{"name": "trivial", "max": 20},
                                         {"name": "huge", "max": None}]}
    page = _text(render.render_html(_named(), manifest))
    assert "0–20" in page and "21+" in page
    assert "0–50" not in page


def test_size_lens_rows_carry_their_line_range():
    recs = [_pr(str(i), "alice", ["bob"], "18.0") for i in range(1, 4)]
    data = agg.aggregate([compute_pr_metrics(r, SIZED) for r in recs],
                         SIZED).model_dump(mode="json")
    manifest = {**MANIFEST, "config": {"lenses": {"size": {"value": "size_band"}}}}
    page = _text(render.render_html(data, manifest))
    lens = page[page.index("By size"):]
    assert re.search(r"small\s+51–150 lines", lens)   # the builder's diffstat is small


# ── §1h rejected, split by who closed it ─────────────────────────────────────
def _closed(id, closer, is_bot=False):
    close = {"type": "state_change", "actor": {"id": closer, "is_bot": is_bot},
             "timestamp": at(hours=5), "from": "OPEN", "to": "DECLINED"}
    return ForgeRecord.model_validate(neutral_record(
        id=id, state="DECLINED", repo="o/r", activity=[push("alice", at(0)), close]))


def _with_rejections():
    recs = [_pr("1", "alice", ["bob"], "18.0"), _closed("2", "bob"),
            _closed("3", "stale[bot]", True), _closed("4", "stale[bot]", True)]
    return agg.aggregate([compute_pr_metrics(r, CONFIG) for r in recs],
                         CONFIG).model_dump(mode="json")


def test_rejected_is_shown_with_its_person_bot_split():
    text = " ".join(_text(render.render_html(_with_rejections(), MANIFEST)).split())
    assert "Rejected 3" in text and "Declined" not in text
    assert "by a person 1 · by a bot 2" in text


def test_maintainer_push_share_of_merged_is_shown():
    data = _with_rejections()
    data["summary"]["maintainer_push_rate"] = 0.25
    text = " ".join(_text(render.render_html(data, MANIFEST)).split())
    assert "Merged with a maintainer push 25%" in text


def test_the_closer_is_never_named():
    page = render.render_html(_with_rejections(), MANIFEST)
    assert "stale[bot]" not in page and "bob" not in page


def _share_tile(rate):
    return render.render_html({"summary": {"n_prs": 1000, "maintainer_push_rate": rate},
                               "state_distribution": {"MERGED": 1000}})


@pytest.mark.parametrize("rate, shown", [(0.0, "0%"), (1.0, "100%"), (0.35, "35%")])
def test_a_share_reads_as_a_whole_percent(rate, shown):
    assert f'maintainer push</div><div class="value">{shown}</div>' in _share_tile(rate)


@pytest.mark.parametrize("rate, shown", [(0.003, "&lt;1%"), (0.997, "&gt;99%")])
def test_a_share_near_the_ends_never_rounds_to_none_or_all(rate, shown):
    assert f'maintainer push</div><div class="value">{shown}</div>' in _share_tile(rate)
