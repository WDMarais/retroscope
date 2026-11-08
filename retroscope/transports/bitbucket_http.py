"""Live Bitbucket Cloud REST transport.

Implements the `transport.fetch(resource)` seam that `fetch.get` consumes (§12)
for Bitbucket Cloud, returning the segments `backends.bitbucket` reads (§1i):

- `metadata`: the PR object (`/pullrequests/{id}`), fatal if missing.
- `activity`: `{"activity": [...], "commits": [...]}`, the PR's activity rows
  (updates, approvals, changes_requested, comments) and its commits.
- `comments`: `{"comments": [...]}`.
- `diffstat`: `{"diffstat": [...]}`.

Every list is paginated by the body's `next` link up to a bounded cap. A 404
raises `LookupError` (fetch.get treats a metadata 404 as fatal, the rest as
recorded non-core failures); other HTTP errors raise `RuntimeError` naming the
fix; a stall raises `TimeoutError`, which the runner skips per PR.

Stdlib-only (urllib). Auth: a token (arg or BITBUCKET_TOKEN). With
BITBUCKET_EMAIL set the token is an API token sent as Basic email:token;
without it, an access token sent as Bearer. No token reads public repos
anonymously.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from retroscope.transports.errors import ForgeError

_API = "https://api.bitbucket.org/2.0/repositories"
_MAX_PAGES = 40          # bound pagination (up to 40*50 = 2000 items/resource)
_PAGELEN = 50
DEFAULT_TIMEOUT_SECONDS = 30.0
_STATES = ("OPEN", "MERGED", "DECLINED", "SUPERSEDED")


class BitbucketTransport:
    """Fetches one PR's resources from the Bitbucket Cloud REST API.

    Constructed per PR: `BitbucketTransport("atlassian", "some-repo", 239)`.
    """

    def __init__(self, workspace, repo, pr_number, token=None,
                 timeout=DEFAULT_TIMEOUT_SECONDS, since=None):
        self.workspace = workspace
        self.since = since
        self.repo = repo
        self.pr = pr_number
        self.token = token or os.environ.get("BITBUCKET_TOKEN")
        self.email = os.environ.get("BITBUCKET_EMAIL")
        self.timeout = timeout

    @property
    def _base(self):
        return f"{_API}/{self.workspace}/{self.repo}"

    def fetch(self, resource):
        if self.since is not None:
            raise NotImplementedError("since (spec §12a) not implemented")
        pr = f"{self._base}/pullrequests/{self.pr}"
        if resource == "metadata":
            return self._request(pr)
        if resource == "activity":
            return {"activity": self._get_all(f"{pr}/activity"),
                    "commits": self._get_all(f"{pr}/commits")}
        if resource == "comments":
            return {"comments": self._get_all(f"{pr}/comments")}
        if resource == "diffstat":
            return {"diffstat": self._get_all(f"{pr}/diffstat")}
        raise ValueError(
            f"unknown resource {resource!r}; expected metadata/comments/activity/diffstat")

    # -- HTTP ------------------------------------------------------------------
    def _headers(self):
        headers = {"Accept": "application/json", "User-Agent": "retroscope"}
        if self.token and self.email:
            pair = f"{self.email}:{self.token}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(pair).decode()
        elif self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _request(self, url):
        req = urllib.request.Request(url, headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except TimeoutError as exc:      # stalled mid-response (read timeout)
            raise _timed_out(url, self.timeout) from exc
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise LookupError(
                    f"Bitbucket 404 for {url}: PR or repo not found "
                    f"(check workspace/repo/pr)")
            if exc.code == 429:
                raise ForgeError(
                    f"Bitbucket rate limit hit for {url}; wait and rerun, or set "
                    f"BITBUCKET_TOKEN for a higher limit") from exc
            if exc.code in (401, 403):
                raise ForgeError(
                    f"Bitbucket {exc.code} for {url}: auth/permission problem; check "
                    f"BITBUCKET_TOKEN (and BITBUCKET_EMAIL for an API token)") from exc
            raise ForgeError(f"Bitbucket {exc.code} for {url}: {exc.reason}") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):   # stalled on connect/send
                raise _timed_out(url, self.timeout) from exc
            raise ForgeError(f"network error reaching {url}: {exc.reason}") from exc

    def _get_all(self, url, params=None, strict=False):
        """Every page's `values`, following the body's `next` link (which carries
        the query forward), bounded by _MAX_PAGES. `strict` refuses rather than
        truncates past the bound."""
        query = urllib.parse.urlencode({**(params or {}), "pagelen": _PAGELEN})
        url = f"{url}?{query}"
        items = []
        for _ in range(_MAX_PAGES):
            body = self._request(url)
            items.extend(body.get("values", []))
            url = body.get("next")
            if not url:
                return items
        if strict:
            raise ForgeError(
                f"more than {_MAX_PAGES * _PAGELEN} results for {url.split('?')[0]}; "
                f"narrow the window")
        return items


def search_pr_numbers(workspace, repo, created_from, created_to, token=None,
                      timeout=DEFAULT_TIMEOUT_SECONDS):
    """PR ids created in [created_from, created_to] (YYYY-MM-DD, inclusive): the
    cohort-membership gate on created_on (§1f). Bitbucket lists only OPEN PRs
    unless asked, so the query names every state. Refuses rather than truncates:
    a silently smaller cohort would bias every statistic."""
    client = BitbucketTransport(workspace, repo, None, token=token, timeout=timeout)
    end = dt.date.fromisoformat(created_to) + dt.timedelta(days=1)
    states = " OR ".join(f'state = "{s}"' for s in _STATES)
    q = (f"created_on >= {created_from}T00:00:00 AND "
         f"created_on < {end.isoformat()}T00:00:00 AND ({states})")
    values = client._get_all(f"{client._base}/pullrequests", {"q": q}, strict=True)
    return sorted({pr["id"] for pr in values})


def search_active_pr_numbers(workspace, repo, before, token=None,
                             timeout=DEFAULT_TIMEOUT_SECONDS):
    """PR ids created before `before` (YYYY-MM-DD) and updated on or after it, in
    every state: the pre-window PRs that may hold in-window events (§17, run
    --bunching).

    `before` is a project-local date; the updated bound starts a day earlier so no
    UTC offset can drop a PR updated in the window's first local hours. Overshoot is
    harmless, since out-of-window events are not counted. Refuses rather than
    truncates, as the cohort search does."""
    client = BitbucketTransport(workspace, repo, None, token=token, timeout=timeout)
    since = dt.date.fromisoformat(before) - dt.timedelta(days=1)
    states = " OR ".join(f'state = "{s}"' for s in _STATES)
    q = (f"created_on < {before}T00:00:00 AND "
         f"updated_on >= {since.isoformat()}T00:00:00 AND ({states})")
    values = client._get_all(f"{client._base}/pullrequests", {"q": q}, strict=True)
    return sorted({pr["id"] for pr in values})


def _timed_out(url, timeout):
    """A stall is its own error type (builtin TimeoutError), distinct from the
    RuntimeError family: the runner skips a timed-out PR and continues, whereas a
    rate-limit/auth RuntimeError must still abort the batch loudly."""
    return TimeoutError(
        f"Bitbucket request timed out after {timeout:g}s for {url}: the connection "
        f"stalled; rerun (only this PR is affected) or raise --request-timeout")
