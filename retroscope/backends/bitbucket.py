"""Bitbucket backend. Raw Bitbucket PR payload → forge-neutral ForgeRecord (§1, §1i).

The other half of the GitHub ∩ Bitbucket contract: the same PR expressed as
Bitbucket raw must fall out as the *same* neutral record as its GitHub twin,
modulo the forge-specific `enrichment` block.

Raw input is the PR object (`/pullrequests/{id}`) with four lists spread on top:
`activity` (`/activity`, newest first), `comments`, `diffstat` and `commits` (the
branch as it ended). Every activity `update` row is a snapshot of the PR: `state`,
`draft`, `author` (who caused the row), `date`, `source.commit.hash` (the head) and
`changes` (what the row changed). The readings, per §1i:

  * state change: only from `changes.status`; actor = the row's author (§1h closer);
  * draft: `changes.draft` → DRAFT↔OPEN transitions (§2c);
  * pushes: each change of head between rows, by the row's author (§1h);
  * force push: a push whose previous head is gone from `commits` (approximate);
  * reviewer provenance: the earliest row adding/removing a reviewer (§1g);
  * comments: neutral core, with `inline.{from,to}` in the enrichment block (§12).

Every account reference is canonicalised through `identity.resolve_person` so a
human's many spellings collapse to one `Person.id` (§1d).
"""

from __future__ import annotations

from retroscope import identity, timeutil
from retroscope.config import load_config
from retroscope.records import (ActivityEvent, Comment, Diffstat, DiffstatFile,
                                DiffstatTotals, ForgeRecord, Metadata, ReviewerRef)

# PR state → neutral state. SUPERSEDED (a PR replaced by another) is closed unmerged.
_STATE = {"OPEN": "OPEN", "MERGED": "MERGED", "DECLINED": "DECLINED",
          "SUPERSEDED": "DECLINED"}
# `changes.status.new` on the row that closed the PR → neutral terminal state.
_STATUS = {"fulfilled": "MERGED", "rejected": "DECLINED", "superseded": "DECLINED"}

# Bitbucket files default reviewers as the author's own adds at creation; adds by the
# author this soon after open read as roster (§1i).
_CREATION_WINDOW_SECONDS = 60


def _person(account, config):
    """Canonicalise one raw Bitbucket account to a neutral Person (§1d)."""
    return identity.resolve_person(account or {}, config=config)


def _actor(p):
    return {"id": p.id, "is_bot": p.is_bot}


def _sorted_activity(activity):
    """Activity oldest first. The feed comes newest first; reversing before a stable
    sort keeps same-timestamp rows in the order they happened."""
    def when(a):
        for kind, key in (("update", "date"), ("approval", "date"),
                          ("changes_requested", "date"), ("comment", "created_on")):
            if isinstance(a.get(kind), dict):
                return timeutil.parse(a[kind].get(key))
        return None
    dated = [a for a in reversed(activity or []) if when(a) is not None]
    return sorted(dated, key=when)


def _head(update):
    return ((update.get("source") or {}).get("commit") or {}).get("hash")


def _same(a, b):
    """One commit under two spellings: activity rows and `merge_commit` carry
    abbreviated hashes, `/commits` full ones."""
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


def _find(commits, sha):
    """The branch commit `sha` abbreviates, or None if it was rewritten away."""
    return next((c for c in commits if _same(c.get("hash"), sha)), None)


def to_record(raw, *, config=None, fetched_at=None) -> ForgeRecord:
    config = load_config(config)
    author = _person(raw.get("author", {}), config)
    created = raw.get("created_on")
    rows = _sorted_activity(raw.get("activity", []))
    updates = [a["update"] for a in rows if "update" in a]

    # ── reviews: approvals and change requests ───────────────────────────────
    activity, approval_times = [], []
    for a in rows:
        for kind in ("approval", "changes_requested"):
            if kind in a:
                e = a[kind]
                p = _person(e.get("user", {}), config)
                activity.append(ActivityEvent(type=kind, actor=_actor(p),
                                              timestamp=e.get("date")))
                if kind == "approval":
                    approval_times.append(e.get("date"))

    # ── state changes: status (terminal) and draft toggles ───────────────────
    merged_at = None
    for u in updates:
        changes = u.get("changes") or {}
        by = _person(u.get("author", {}), config)
        to_state = _STATUS.get((changes.get("status") or {}).get("new"))
        if to_state:
            activity.append(ActivityEvent(type="state_change", actor=_actor(by),
                                          timestamp=u.get("date"),
                                          **{"from": "OPEN", "to": to_state}))
            if to_state == "MERGED" and merged_at is None:
                merged_at = u.get("date")
        draft = changes.get("draft")
        if draft and bool(draft.get("old")) != bool(draft.get("new")):
            frm, to = ("DRAFT", "OPEN") if draft.get("old") else ("OPEN", "DRAFT")
            activity.append(ActivityEvent(type="state_change", actor=_actor(by),
                                          timestamp=u.get("date"),
                                          **{"from": frm, "to": to}))
    if merged_at is None:
        merged_at = next((u.get("date") for u in updates if u.get("state") == "MERGED"),
                         None)

    # ── pushes: each change of head between rows (§1i) ───────────────────────
    commits = [c for c in raw.get("commits") or [] if c.get("hash")]
    merge_commit = (raw.get("merge_commit") or {}).get("hash")
    push_source, previous = None, None
    for u in updates:
        head = _head(u)
        if not head or head == previous:
            continue
        push_source = "updates"
        by = _person(u.get("author", {}), config)
        ts = u.get("date")
        commit = _find(commits, head) or {}
        late = (by.id != author.id and approval_times
                and any(timeutil.parse(a) < timeutil.parse(ts) for a in approval_times))
        activity.append(ActivityEvent(
            type="push", actor=_actor(by), timestamp=ts,
            is_merge_from_base=(not _same(head, merge_commit)
                                and len(commit.get("parents") or []) >= 2),
            commit_author=_commit_author(commit),
            non_author_push_after_approval=bool(late)))
        if previous is not None and commits and _find(commits, previous) is None:
            activity.append(ActivityEvent(type="force_push", actor=_actor(by),
                                          timestamp=ts))
        previous = head

    approval_after_merge = bool(
        merged_at and any(timeutil.parse(a) > timeutil.parse(merged_at)
                          for a in approval_times))

    # ── comments: neutral core + bitbucket inline enrichment ─────────────────
    comments, enrich_comments = [], []
    for c in raw.get("comments", []):
        p = _person(c.get("user", {}), config)
        inline = c.get("inline") or {}
        comments.append(Comment(
            id=c["id"], author=p, content=(c.get("content") or {}).get("raw", ""),
            created_on=c["created_on"],
            updated_on=c.get("updated_on", c["created_on"]),
            is_bot=p.is_bot, is_inline=bool(inline), path=inline.get("path"),
            parent_id=(c.get("parent") or {}).get("id") if c.get("parent") else None,
            pending=bool(c.get("pending")), deleted=bool(c.get("deleted"))))
        if inline and (inline.get("from") is not None or inline.get("to") is not None):
            enrich_comments.append({"id": c["id"], "from_line": inline.get("from"),
                                    "to_line": inline.get("to")})

    # ── diffstat ──────────────────────────────────────────────────────────────
    files = [DiffstatFile(path=(f.get("new") or f.get("old") or {}).get("path", ""),
                          lines_added=f.get("lines_added", 0),
                          lines_removed=f.get("lines_removed", 0))
             for f in raw.get("diffstat", [])]
    la = sum(f.lines_added for f in files)
    lr = sum(f.lines_removed for f in files)
    diffstat = Diffstat(files=files, totals=DiffstatTotals(
        lines_added=la, lines_removed=lr, lines_changed=la + lr, file_count=len(files)))

    state = _STATE.get(raw.get("state"), raw.get("state"))
    if state == "OPEN" and raw.get("draft"):
        state = "DRAFT"

    metadata = Metadata(
        id=str(raw.get("id")), author=author, state=state,
        created_on=created, merged_on=merged_at,
        reviewers=_reviewers(raw, updates, author, config),
        fetched_at=fetched_at, description=raw.get("description"),
        approval_after_merge=approval_after_merge, title=raw.get("title"),
        repo=((raw.get("destination") or {}).get("repository") or {}).get("full_name"),
        target_branch=((raw.get("destination") or {}).get("branch") or {}).get("name"),
        push_source=push_source)

    return ForgeRecord(metadata=metadata, comments=comments, activity=activity,
                       diffstat=diffstat,
                       enrichment={"bitbucket": {"comments": enrich_comments}})


def _commit_author(commit):
    """Who wrote the pushed head: its linked account, else the raw signature."""
    if not commit:
        return None
    sig = commit.get("author") or {}
    return identity._account_key(sig.get("user")) or sig.get("raw") or None


def _reviewers(raw, updates, author, config):
    """The roster with provenance (§1g, §1i): the PR's reviewers plus anyone a row
    added; the earliest row adding or removing a reviewer decides their origin."""
    created = timeutil.parse(raw.get("created_on"))
    first = {}                          # account key → (row, kind, account)
    for u in updates:                   # oldest first: the first mention wins
        changes = (u.get("changes") or {}).get("reviewers") or {}
        for kind in ("added", "removed"):
            for acct in changes.get(kind) or []:
                key = identity._account_key(acct)
                if key and key not in first:
                    first[key] = (u, kind, acct)

    roster = {}                         # account key → raw account, in first-seen order
    for acct in raw.get("reviewers", []):
        roster.setdefault(identity._account_key(acct), acct)
    for key, (_u, kind, acct) in first.items():
        if kind == "added":
            roster.setdefault(key, acct)

    refs = []
    for key, acct in roster.items():
        p = _person(acct, config)
        u, kind, _ = first.get(key, (None, None, None))
        if kind != "added":
            origin, assigned = "roster", raw.get("created_on")
        else:
            by = _person(u.get("author", {}), config)
            assigned = u.get("date")
            lag = (timeutil.parse(assigned) - created).total_seconds()
            if by.is_bot:
                origin = "round_robin"
            elif by.id == author.id:
                origin = "roster" if lag <= _CREATION_WINDOW_SECONDS else "author_picked"
            else:
                origin = "escalated"
        selection = "auto" if origin in ("round_robin", "roster") else "hand"
        refs.append(ReviewerRef(person=p, origin=origin, selection=selection,
                                assigned_at=assigned))
    return refs
