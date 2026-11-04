"""GitHub backend. Raw GitHub PR payload → forge-neutral ForgeRecord (§1).

One half of the GitHub ∩ Bitbucket contract: the same neutral record must fall
out of both backends. GitHub specifics: `type: "Bot"` → is_bot (§1c), review
states APPROVED/CHANGES_REQUESTED → approval/changes_requested events (§1b),
diff-relative inline anchors (position/commit_id) land in the github enrichment
block (§12), draft history falls back to `ready_for_review` / created_on (§2c gap).
"""

from __future__ import annotations

from retroscope import identity
from retroscope.config import load_config
from retroscope.records import (ActivityEvent, Comment, Diffstat, DiffstatFile,
                                DiffstatTotals, ForgeRecord, Metadata, Person,
                                ReviewerRef)

_REVIEW_EVENT = {"APPROVED": "approval", "CHANGES_REQUESTED": "changes_requested"}


def _person(account, config) -> Person:
    return Person(id=account.get("login", ""),
                  name=account.get("login"),
                  is_bot=identity.is_bot(account, config))


def _state(raw) -> str:
    # closed first: GitHub keeps `draft: true` on a draft that was closed unmerged
    if raw.get("state") == "closed":
        return "MERGED" if raw.get("merged") else "DECLINED"
    if raw.get("draft"):
        return "DRAFT"
    return "OPEN"


# ── timeline assembly: raw /issues timeline → normalised events ──────────────
# Cache envelopes written before the transport kept these whole carry the already
# normalised `timeline` instead; `_timeline` reads either. Pushes are read apart, by
# `_pushes` (§1h), from workflow runs or commits.
def _timeline(raw):
    if "pr_commits" in raw or "issue_timeline" in raw:
        return _issue_events(raw.get("issue_timeline") or [])
    return raw.get("timeline", [])


# ── pushes (§1h): from workflow runs when any matches, else from commits ──────
_OPENING_RUN_SLACK_MINUTES = 10   # a run this soon after open is the opening push's CI
_PR_RUN_EVENTS = ("pull_request", "pull_request_target")


def _pushes(raw, pr_author, config):
    """→ (push_source, [push dicts]) — each {actor: Person, ts, is_merge_from_base,
    commit_author}, in time order. push_source is None when no push was seen."""
    commits = raw.get("pr_commits")
    if commits is None:                                  # format-1 cache entry
        commits_pushes = [
            {"actor": _person({"login": (ev.get("actor") or {}).get("login", pr_author.id)},
                              config),
             "ts": ev.get("created_at"),
             "is_merge_from_base": bool(ev.get("is_merge_from_base")),
             "commit_author": None}
            for ev in raw.get("timeline", []) if ev.get("event") == "committed"]
    else:
        commits_pushes = _commit_pushes(commits, pr_author, config)
    runs = _pr_runs(raw)
    if runs:
        merges = {c.get("sha") for c in commits or [] if len(c.get("parents") or []) >= 2}
        return "runs", _run_pushes(runs, merges, raw, pr_author, config)
    return ("commits" if commits_pushes else None), commits_pushes


def _pr_runs(raw):
    """The PR's own runs, first per head SHA: PR-triggered, from its head repo and
    branch, created between its open and close. Time-ordered."""
    head = raw.get("head") or {}
    repo, ref = (head.get("repo") or {}).get("full_name"), head.get("ref")
    opened, closed = raw.get("created_at"), raw.get("closed_at")
    from retroscope import timeutil
    first = {}
    for r in raw.get("workflow_runs") or []:
        ts = r.get("created_at")
        if (r.get("event") not in _PR_RUN_EVENTS or r.get("head_branch") != ref
                or (r.get("head_repository") or {}).get("full_name") != repo
                or not ts or timeutil.parse(ts) < timeutil.parse(opened)
                or (closed and timeutil.parse(ts) > timeutil.parse(closed))):
            continue
        sha = r.get("head_sha")
        if sha not in first or timeutil.parse(ts) < timeutil.parse(first[sha]["created_at"]):
            first[sha] = r
    return sorted(first.values(), key=lambda r: timeutil.parse(r["created_at"]))


def _run_pushes(runs, merges, raw, pr_author, config):
    from retroscope import timeutil
    pushes = []
    opened = raw.get("created_at")
    lag = timeutil.hours_between(opened, runs[0]["created_at"]) * 60
    if lag > _OPENING_RUN_SLACK_MINUTES:
        # CI skipped the opening head: the author pushed it for review at open
        pushes.append({"actor": pr_author, "ts": opened, "is_merge_from_base": False,
                       "commit_author": None})
    for r in runs:
        pushes.append({"actor": _person(r.get("actor") or {}, config),
                       "ts": r["created_at"],
                       "is_merge_from_base": r.get("head_sha") in merges,
                       "commit_author": None})
    return pushes


def _commit_pushes(commits, pr_author, config):
    """One push per commit at its committer date. Pusher = the GitHub committer,
    except `web-flow` (GitHub's own UI committer) → the commit's author; the PR author
    when neither is a linked account. A rebase restamps date and committer."""
    pushes = []
    for c in commits:
        commit = c.get("commit") or {}
        sig = commit.get("committer") or commit.get("author") or {}
        committer, author = c.get("committer") or {}, c.get("author") or {}
        if committer.get("login") and committer.get("login") != "web-flow":
            pusher = _person(committer, config)
        elif author.get("login"):
            pusher = _person(author, config)
        else:
            pusher = pr_author
        pushes.append({
            "actor": pusher, "ts": sig.get("date"),
            "is_merge_from_base": len(c.get("parents") or []) >= 2,
            "commit_author": author.get("login") or (commit.get("author") or {}).get("name")
                             or ""})
    return pushes


def _terminal_actor(raw, event, fallback):
    """Who merged / closed: the last such timeline event's actor, else `fallback`."""
    actors = [ev.get("actor") for ev in raw.get("issue_timeline") or []
              if ev.get("event") == event and ev.get("actor")]
    return actors[-1] if actors else fallback


def _issue_events(timeline):
    """Issues timeline → the events not sourced better elsewhere:

    - `ready_for_review` — draft became ready; the only source for ready_at (§2c).
    - `review_requested` — a reviewer was assigned; carries the per-reviewer
      assignment time (backend → ReviewerRef.assigned_at) so reaction.py can arm
      each reviewer at their own request moment rather than first-push-after-open.
      Team requests (no individual `requested_reviewer`) are skipped.
    - `head_ref_force_pushed` — the branch was rewritten, by whom (§1h).

    `committed`/`reviewed` are dropped here (sourced from /commits and /reviews).
    """
    events = []
    for ev in timeline:
        kind = ev.get("event")
        if kind == "ready_for_review":
            events.append({"event": "ready_for_review",
                           "created_at": ev.get("created_at")})
        elif kind == "review_requested":
            who = (ev.get("requested_reviewer") or {}).get("login")
            if who:
                events.append({"event": "review_requested", "reviewer": who,
                               "created_at": ev.get("created_at")})
        elif kind == "head_ref_force_pushed":
            events.append({"event": "force_pushed", "actor": ev.get("actor") or {},
                           "created_at": ev.get("created_at")})
    return events


def to_record(raw, *, config=None, fetched_at=None) -> ForgeRecord:
    config = load_config(config)
    author = _person(raw.get("user", {}), config)

    # ── reviewers (§1g: GitHub requested reviewers are auto/round_robin) ─────
    reviewers = [ReviewerRef(person=_person(u, config), origin="round_robin",
                             selection="auto")
                 for u in raw.get("requested_reviewers", [])]

    # ── comments (review + issue) ───────────────────────────────────────────
    comments, enrich_comments = [], []
    for c in raw.get("review_comments", []) + raw.get("issue_comments", []):
        p = _person(c.get("user", {}), config)
        path = c.get("path")
        comments.append(Comment(
            id=c["id"], author=p, content=c.get("body", ""),
            created_on=c["created_at"], updated_on=c.get("updated_at", c["created_at"]),
            is_bot=p.is_bot, is_inline=path is not None, path=path,
            parent_id=c.get("in_reply_to_id")))
        if c.get("position") is not None or c.get("commit_id") is not None:
            enrich_comments.append({"id": c["id"], "diff_position": c.get("position"),
                                    "commit_id": c.get("commit_id")})

    # ── activity: reviews + timeline events + pushes + terminal state change ───
    activity = []
    approval_times = []
    for r in raw.get("reviews", []):
        etype = _REVIEW_EVENT.get(r.get("state"))
        if etype is None:
            continue
        actor = _person(r.get("user", {}), config)
        ts = r.get("submitted_at")
        activity.append(ActivityEvent(type=etype, actor={"id": actor.id, "is_bot": actor.is_bot},
                                      timestamp=ts))
        if etype == "approval":
            approval_times.append(ts)

    ready_at = None
    requested_at = {}          # reviewer login → earliest review-request time (§3 arming)
    from retroscope import timeutil
    for ev in _timeline(raw):
        kind = ev.get("event")
        if kind == "ready_for_review":
            ready_at = ev.get("created_at")
        elif kind == "review_requested":
            who, ts = ev.get("reviewer"), ev.get("created_at")
            if who and ts and (who not in requested_at
                               or timeutil.parse(ts) < timeutil.parse(requested_at[who])):
                requested_at[who] = ts
        elif kind == "force_pushed":
            actor = _person(ev.get("actor") or {}, config)
            activity.append(ActivityEvent(
                type="force_push", actor={"id": actor.id, "is_bot": actor.is_bot},
                timestamp=ev.get("created_at")))
        elif kind == "reviewed":
            state = (ev.get("state") or "").upper()
            etype = _REVIEW_EVENT.get(state)
            if etype:
                actor_login = (ev.get("actor") or {}).get("login", "")
                ts = ev.get("created_at")
                activity.append(ActivityEvent(
                    type=etype, actor={"id": actor_login, "is_bot": False}, timestamp=ts))
                if etype == "approval":
                    approval_times.append(ts)

    # ── pushes (§1h): read after every approval is known (non-author-after flag) ──
    push_source, pushes = _pushes(raw, author, config)
    for p in pushes:
        ts = p["ts"]
        late = (p["actor"].id != author.id and approval_times
                and any(timeutil.parse(a) < timeutil.parse(ts) for a in approval_times))
        activity.append(ActivityEvent(
            type="push", actor={"id": p["actor"].id, "is_bot": p["actor"].is_bot},
            timestamp=ts, is_merge_from_base=p["is_merge_from_base"],
            commit_author=p["commit_author"],
            non_author_push_after_approval=bool(late)))

    # ── reviewer assignment times (§3): stamp assigned_at from review_requested ──
    # events; append refs for reviewers requested then already-reviewed (GitHub drops
    # those from the requested_reviewers snapshot, so they'd otherwise carry no time).
    for r in reviewers:
        if r.person.id in requested_at:
            r.assigned_at = requested_at[r.person.id]
    known = {r.person.id for r in reviewers}
    for login, ts in requested_at.items():
        if login not in known:
            reviewers.append(ReviewerRef(person=_person({"login": login}, config),
                                         origin="round_robin", selection="auto",
                                         assigned_at=ts))

    # terminal state_change carries who merged / closed (§1h): the PR's merged_by, else
    # the timeline actor; a closer is only in the timeline (unknown → id "").
    merged_at = raw.get("merged_at")
    if merged_at:
        merger = _person(raw.get("merged_by")
                         or _terminal_actor(raw, "merged", raw.get("user", {})), config)
        activity.append(ActivityEvent(
            type="state_change", actor={"id": merger.id, "is_bot": merger.is_bot},
            timestamp=merged_at, **{"from": "OPEN", "to": "MERGED"}))
    elif _state(raw) == "DECLINED":
        # A closed-unmerged PR is DECLINED; emit its terminal from closed_at so reaction
        # ._terminal reads a real decline time instead of falling back to now/fetched_at
        # (which overstated abandoned-PR windows).
        closed_at = raw.get("closed_at")
        if closed_at:
            closer = _person(_terminal_actor(raw, "closed", {}), config)
            activity.append(ActivityEvent(
                type="state_change", actor={"id": closer.id, "is_bot": closer.is_bot},
                timestamp=closed_at, **{"from": "OPEN", "to": "DECLINED"}))

    # approval-after-merge data-quality flag (§1b): retained, surfaced, not dropped
    approval_after_merge = bool(
        merged_at and any(timeutil.parse(a) > timeutil.parse(merged_at)
                          for a in approval_times))

    # ── diffstat ────────────────────────────────────────────────────────────
    files = [DiffstatFile(path=f["filename"], lines_added=f.get("additions", 0),
                          lines_removed=f.get("deletions", 0))
             for f in raw.get("files", [])]
    la, lr = raw.get("additions", 0), raw.get("deletions", 0)
    diffstat = Diffstat(files=files, totals=DiffstatTotals(
        lines_added=la, lines_removed=lr, lines_changed=la + lr,
        file_count=raw.get("changed_files", len(files))))

    metadata = Metadata(
        id=str(raw.get("number")), author=author, state=_state(raw),
        created_on=raw.get("created_at"), merged_on=merged_at, reviewers=reviewers,
        fetched_at=fetched_at, ready_at=ready_at, description=raw.get("body"),
        approval_after_merge=approval_after_merge, title=raw.get("title"),
        repo=((raw.get("base") or {}).get("repo") or {}).get("full_name"),
        target_branch=(raw.get("base") or {}).get("ref"), push_source=push_source)

    return ForgeRecord(metadata=metadata, comments=comments, activity=activity,
                       diffstat=diffstat,
                       enrichment={"github": {"comments": enrich_comments}})
