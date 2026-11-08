"""Glue BELOW the spec boundary: the pre-window search behind `run --bunching`.

`search_active_pr_numbers(owner, repo, before)` lists PRs created before the window
and updated since (a day early, so no UTC offset drops one), with the cohort
search's paging and refusals.
"""

import re
import urllib.parse

import pytest

from retroscope.transports import bitbucket_http, github_http
from retroscope.transports.errors import ForgeError

pytestmark = pytest.mark.glue


@pytest.fixture(autouse=True)
def _no_ambient_credentials(monkeypatch):
    for var in ("GITHUB_TOKEN", "BITBUCKET_TOKEN", "BITBUCKET_EMAIL"):
        monkeypatch.delenv(var, raising=False)


# ── GitHub ─────────────────────────────────────────────────────────────────
def _github_pages(monkeypatch, pages):
    asked = []

    def request(self, url):
        asked.append(url)
        m = re.search(r"[?&]page=(\d+)", url)
        i = int(m.group(1)) if m else 0
        link = (f'<https://api.github.com/search?page={i + 1}>; rel="next"'
                if i + 1 < len(pages) else None)
        return pages[i], {"Link": link}
    monkeypatch.setattr(github_http.GitHubTransport, "_request", request)
    return asked


def test_github_queries_created_before_and_updated_since_a_day_early(monkeypatch):
    asked = _github_pages(monkeypatch, [
        {"total_count": 3, "items": [{"number": 9}, {"number": 2}]},
        {"total_count": 3, "items": [{"number": 4}, {"number": 2}]}])
    assert github_http.search_active_pr_numbers("o", "r", "2026-04-01") == [2, 4, 9]
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(asked[0]).query)["q"][0]
    assert q == "repo:o/r is:pr created:<2026-04-01 updated:>=2026-03-31"


@pytest.mark.parametrize("page, match", [
    ({"total_count": 1001, "items": []}, "narrow the window"),
    ({"total_count": 2, "incomplete_results": True, "items": []}, "incomplete"),
])
def test_github_refuses_rather_than_truncating(monkeypatch, page, match):
    _github_pages(monkeypatch, [page])
    with pytest.raises(ForgeError, match=match):
        github_http.search_active_pr_numbers("o", "r", "2026-04-01")


# ── Bitbucket ──────────────────────────────────────────────────────────────
BB = "https://api.bitbucket.org/2.0/repositories/ws/r/pullrequests"


def _bitbucket_pages(monkeypatch, pages):
    asked = []

    def request(self, url):
        asked.append(url)
        assert url.split("?")[0] == BB, url
        return pages.pop(0)
    monkeypatch.setattr(bitbucket_http.BitbucketTransport, "_request", request)
    return asked


def test_bitbucket_queries_every_state_created_before_updated_since(monkeypatch):
    asked = _bitbucket_pages(monkeypatch, [
        {"values": [{"id": 9}, {"id": 4}], "next": f"{BB}?page=2"},
        {"values": [{"id": 4}, {"id": 1}]}])
    assert bitbucket_http.search_active_pr_numbers("ws", "r", "2026-04-01") == [1, 4, 9]
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(asked[0]).query)["q"][0]
    assert "created_on < 2026-04-01T00:00:00" in q
    assert "updated_on >= 2026-03-31T00:00:00" in q
    for state in ("OPEN", "MERGED", "DECLINED", "SUPERSEDED"):
        assert f'state = "{state}"' in q


def test_bitbucket_refuses_rather_than_truncating(monkeypatch):
    monkeypatch.setattr(bitbucket_http, "_MAX_PAGES", 2)
    _bitbucket_pages(monkeypatch, [{"values": [{"id": 1}], "next": f"{BB}?page=2"}] * 3)
    with pytest.raises(ForgeError, match="narrow the window"):
        bitbucket_http.search_active_pr_numbers("ws", "r", "2026-04-01")
