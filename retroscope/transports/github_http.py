"""Live GitHub REST transport — the real counterpart to the test FakeTransport.

Implements the `transport.fetch(resource)` seam that `fetch.get` consumes (§12):
resources are `metadata` (fatal if missing), `comments`, `activity`, `diffstat`.
Each returns the raw GitHub payload segment; `run._flatten` merges the four into
the single flat dict `backends.github.to_record` maps. A 404 on any resource
raises `LookupError` (fetch.get treats a metadata 404 as fatal, the rest as
recorded non-core failures); other HTTP errors raise `RuntimeError` with a
fix-oriented message.

The `activity` segment carries `reviews`, `pr_commits` (/pulls/{pr}/commits),
`issue_timeline` (/issues/{pr}/timeline) exactly as GitHub returned them, and
`workflow_runs` — the Actions runs on the PR's head branch, the only per-push record
GitHub keeps (§1h) — minus the repository objects and URLs every run repeats. The
backend (`backends.github`) turns them into push / ready / review-request events.

Stdlib-only (urllib) so no new dependency. Auth via a token (arg or GITHUB_TOKEN);
unauthenticated works but is rate-limited to 60 req/hr. List endpoints are
paginated via the Link header up to a bounded cap.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from retroscope.transports.errors import ForgeError

_API = "https://api.github.com"
_MAX_PAGES = 20          # bound pagination (up to 20*100 = 2000 items/resource)
_PER_PAGE = 100
# Per-request socket timeout. Without one a stalled connection blocks forever and
# hangs the whole batch (seen live on OCA/sale-workflow); with one it fails as a
# TimeoutError that the runner skips per-PR.
DEFAULT_TIMEOUT_SECONDS = 30.0


class GitHubTransport:
    """Fetches one PR's resources from the GitHub REST API.

    Constructed per PR: `GitHubTransport("psf", "requests", 6432, token=...)`.
    """

    def __init__(self, owner, repo, pr_number, token=None,
                 timeout=DEFAULT_TIMEOUT_SECONDS):
        self.owner = owner
        self.repo = repo
        self.pr = pr_number
        self.token = token or os.environ.get("GITHUB_TOKEN")
        self.timeout = timeout
        self._pr = None          # the PR object, once fetched: runs need its head

    def fetch(self, resource):
        base = f"/repos/{self.owner}/{self.repo}"
        if resource == "metadata":
            # the PR object carries number/user/state/merged/created_at/merged_at,
            # additions/deletions/changed_files, requested_reviewers, body.
            self._pr = self._get(f"{base}/pulls/{self.pr}")
            return self._pr
        if resource == "comments":
            return {
                "review_comments": self._get_all(f"{base}/pulls/{self.pr}/comments"),
                "issue_comments": self._get_all(f"{base}/issues/{self.pr}/comments"),
            }
        if resource == "activity":
            # reviews carry approvals/changes-requested with correct submitted_at.
            # commits and the issues timeline are kept WHOLE (committer, parents,
            # force-push / merge / close actors…) — backends.github normalises them,
            # so a new reading of push or close data needs no refetch (§1b).
            return {
                "reviews": self._get_all(f"{base}/pulls/{self.pr}/reviews"),
                "pr_commits": self._get_all(f"{base}/pulls/{self.pr}/commits"),
                "issue_timeline": self._get_all(f"{base}/issues/{self.pr}/timeline"),
                "workflow_runs": self._workflow_runs(base),
            }
        if resource == "diffstat":
            return {"files": self._get_all(f"{base}/pulls/{self.pr}/files")}
        raise ValueError(
            f"unknown resource {resource!r}; expected metadata/comments/activity/diffstat")

    def _workflow_runs(self, base):
        """Actions runs on the PR's head branch since it opened, unfiltered by repo
        or event (the backend picks the PR's own), trimmed of repeated repo objects.
        [] when the head repo is gone (deleted fork): there is no branch to ask for."""
        pr = self._pr or self._get(f"{base}/pulls/{self.pr}")
        head = pr.get("head") or {}
        if not (head.get("repo") and head.get("ref")):
            return []
        query = urllib.parse.urlencode({"branch": head["ref"],
                                        "created": f">={pr['created_at'][:10]}"})
        return [_trim_run(r) for r in
                self._get_all(f"{base}/actions/runs?{query}", key="workflow_runs")]

    # ── HTTP ────────────────────────────────────────────────────────────────
    def _request(self, url):
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "retroscope",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                return body, resp.headers
        except TimeoutError as exc:      # stalled mid-response (read timeout)
            raise _timed_out(url, self.timeout) from exc
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise LookupError(
                    f"GitHub 404 for {url} — PR or repo not found (check owner/repo/pr)")
            if exc.code in (401, 403):
                remaining = exc.headers.get("X-RateLimit-Remaining")
                if remaining == "0":
                    raise ForgeError(
                        f"GitHub rate limit hit for {url} — set GITHUB_TOKEN (or --token) "
                        f"to raise the limit to 5000/hr") from exc
                raise ForgeError(
                    f"GitHub {exc.code} for {url} — auth/permission problem; check the "
                    f"token scope") from exc
            raise ForgeError(f"GitHub {exc.code} for {url}: {exc.reason}") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):   # stalled on connect/send
                raise _timed_out(url, self.timeout) from exc
            raise ForgeError(f"network error reaching {url}: {exc.reason}") from exc

    def _get(self, path):
        body, _ = self._request(_API + path)
        return body

    def _get_all(self, path, key=None):
        """Paginate a list endpoint via the Link header, bounded by _MAX_PAGES.
        `key` names the list inside an object-wrapped page ({total_count, key: […]})."""
        sep = "&" if "?" in path else "?"
        url = f"{_API}{path}{sep}per_page={_PER_PAGE}"
        items = []
        for _ in range(_MAX_PAGES):
            body, headers = self._request(url)
            if key is not None:
                body = body.get(key, [])
            if not isinstance(body, list):
                return body
            items.extend(body)
            nxt = _next_link(headers.get("Link"))
            if not nxt:
                break
            url = nxt
        return items


_SEARCH_CAP = 1000       # GitHub search returns at most 1000 results per query


def search_pr_numbers(owner, repo, created_from, created_to, token=None,
                      timeout=DEFAULT_TIMEOUT_SECONDS):
    """PR numbers created in [created_from, created_to] (YYYY-MM-DD, inclusive) —
    the cohort-membership gate on created_on (§1f), open/merged/declined alike.

    Refuses rather than truncates: past the search cap, or when GitHub flags the
    results incomplete, a silently smaller cohort would bias every statistic."""
    return _search_numbers(
        owner, repo, f"created:{created_from}..{created_to}",
        f"created {created_from}..{created_to}", token, timeout)


def search_active_pr_numbers(owner, repo, before, token=None,
                             timeout=DEFAULT_TIMEOUT_SECONDS):
    """PR numbers created before `before` (YYYY-MM-DD) and updated on or after it:
    the pre-window PRs that may hold in-window events (§17, run --bunching).

    `before` is a project-local date; the updated bound starts a day earlier so no
    UTC offset can drop a PR updated in the window's first local hours. Overshoot is
    harmless, since out-of-window events are not counted. Same cap and
    incomplete-results refusals as the cohort search."""
    since = (dt.date.fromisoformat(before) - dt.timedelta(days=1)).isoformat()
    return _search_numbers(
        owner, repo, f"created:<{before} updated:>={since}",
        f"created before {before} and updated since {since}", token, timeout)


def _search_numbers(owner, repo, qualifiers, described, token, timeout):
    """Sorted unique PR numbers matching `repo:o/r is:pr <qualifiers>`, all pages.
    Past the search cap, or with incomplete results, raises ForgeError; `described`
    names the selection in the cap message."""
    client = GitHubTransport(owner, repo, None, token=token, timeout=timeout)
    query = urllib.parse.quote(f"repo:{owner}/{repo} is:pr {qualifiers}")
    url = (f"{_API}/search/issues?q={query}&sort=created&order=asc"
           f"&per_page={_PER_PAGE}")
    numbers = []
    while url:
        body, headers = client._request(url)
        if body.get("total_count", 0) > _SEARCH_CAP:
            raise ForgeError(
                f"{owner}/{repo}: {body['total_count']} PRs {described} — over "
                f"GitHub's search cap of {_SEARCH_CAP}; narrow the window")
        if body.get("incomplete_results"):
            raise ForgeError(
                f"{owner}/{repo}: GitHub returned incomplete search results "
                f"(it timed out server-side); rerun")
        numbers.extend(item["number"] for item in body.get("items", []))
        url = _next_link(headers.get("Link"))
    return sorted(set(numbers))


def _trim_run(run):
    """A workflow run minus what repeats on every run: the repository objects (the
    head repo keeps its full_name, the §1h filter) and API/HTML URLs."""
    kept = {k: v for k, v in run.items()
            if k not in ("repository", "head_repository")
            and k != "url" and not k.endswith("_url")}
    kept["head_repository"] = {"full_name": (run.get("head_repository") or {})
                               .get("full_name")}
    for who in ("actor", "triggering_actor"):
        if run.get(who):
            kept[who] = {"login": run[who].get("login"), "type": run[who].get("type")}
    return kept


def _timed_out(url, timeout):
    """A stall is its own error type (builtin TimeoutError), distinct from the
    RuntimeError family: the runner skips a timed-out PR and continues, whereas a
    rate-limit/auth RuntimeError must still abort the batch loudly."""
    return TimeoutError(
        f"GitHub request timed out after {timeout:g}s for {url} — the connection "
        f"stalled; rerun (only this PR is affected) or raise --request-timeout")


def _next_link(link_header):
    """Extract the rel="next" URL from a GitHub Link header, if any."""
    if not link_header:
        return None
    for part in link_header.split(","):
        segments = part.split(";")
        if len(segments) < 2:
            continue
        if 'rel="next"' in segments[1]:
            return segments[0].strip().strip("<>")
    return None
