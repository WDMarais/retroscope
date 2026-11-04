"""Shared test-data builders for the retroscope spec harness.

These construct plain-dict test data in the *forge-neutral* record shape (spec
§1a) and documented config defaults. They are test fixtures — deliberately not
production symbols. Metrics tests build a record dict here, then bridge it into
the real model via `retroscope.records.ForgeRecord.model_validate(...)` in the
test body so the xfail lands on the behaviour under test, not on data construction.

Time is fixed and explicit (no wall-clock in tests): everything is relative to T0.
"""

from datetime import datetime, timedelta, timezone

T0 = datetime(2026, 5, 22, 10, 0, 0, tzinfo=timezone.utc)  # canonical "opened" instant
NOW = datetime(2026, 6, 30, 10, 0, 0, tzinfo=timezone.utc)  # canonical snapshot / fetched_at


def iso(dt):
    """UTC ISO-8601 with Z, matching forge payloads."""
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def at(hours=0, days=0, minutes=0):
    """A timestamp offset from T0, as an ISO string."""
    return iso(T0 + timedelta(hours=hours, days=days, minutes=minutes))


# ── forge-neutral record pieces (§1a) ───────────────────────────────────────
def person(pid, code=None, name=None, is_bot=False):
    return {"id": pid, "code": code, "name": name or pid, "is_bot": is_bot}


def reviewer(pid, origin="round_robin", assigned_at=None, selection=None, is_bot=False):
    # §1g: selection precomputed from origin (auto = round_robin∪roster; hand = author_picked∪escalated)
    if selection is None:
        selection = "auto" if origin in ("round_robin", "roster") else "hand"
    return {"person": person(pid, is_bot=is_bot), "origin": origin,
            "assigned_at": assigned_at or iso(T0), "selection": selection}


def comment(cid, author, created_on, content="lgtm", is_bot=False, is_inline=False,
            path=None, parent_id=None, resolved_at=None, updated_on=None,
            pending=False, deleted=False):
    return {
        "id": cid,
        "author": person(author, is_bot=is_bot),
        "content": content,
        "created_on": created_on,
        "updated_on": updated_on or created_on,
        "is_bot": is_bot,
        "is_inline": is_inline,
        "path": path,
        "parent_id": parent_id,
        "resolution": {"resolved_at": resolved_at} if resolved_at else None,
        # live-comment predicate inputs (§1e): a comment is live iff not pending and not deleted
        "pending": pending,
        "deleted": deleted,
    }


def event(etype, actor, timestamp, is_bot=False, **extra):
    ev = {"type": etype, "actor": {"id": actor, "is_bot": is_bot}, "timestamp": timestamp}
    ev.update(extra)
    return ev


def push(actor, timestamp, lines_added=10, lines_removed=0, is_merge_from_base=False, is_bot=False):
    return event("push", actor, timestamp, is_bot=is_bot, lines_added=lines_added,
                 lines_removed=lines_removed, is_merge_from_base=is_merge_from_base)


def approval(actor, timestamp, is_bot=False):
    return event("approval", actor, timestamp, is_bot=is_bot)


def changes_requested(actor, timestamp, is_bot=False):
    return event("changes_requested", actor, timestamp, is_bot=is_bot)


def state_change(to, timestamp, frm="OPEN", actor="j.doe"):
    return event("state_change", actor, timestamp, **{"from": frm, "to": to})


def diffstat(files=None, lines_added=None, lines_removed=None):
    if files is None:
        files = [{"path": "models/a.py", "lines_added": 50, "lines_removed": 10}]
    la = lines_added if lines_added is not None else sum(f["lines_added"] for f in files)
    lr = lines_removed if lines_removed is not None else sum(f["lines_removed"] for f in files)
    return {
        "files": files,
        "totals": {
            "lines_added": la,
            "lines_removed": lr,
            "lines_changed": la + lr,
            "file_count": len(files),
        },
    }


def neutral_record(id="123", author="j.doe", state="MERGED",
                   created_on=None, merged_on=None, reviewers=None,
                   comments=None, activity=None, diff=None,
                   fetched_at=None, ready_at=None, enrichment=None,
                   title=None, target_branch=None, repo=None):
    """A forge-neutral ForgeRecord as a plain dict (§1a)."""
    return {
        "metadata": {
            "id": id,
            "author": person(author),
            "state": state,
            "created_on": created_on or iso(T0),
            "merged_on": merged_on,
            "reviewers": reviewers if reviewers is not None else [],
            "fetched_at": fetched_at or iso(NOW),
            "ready_at": ready_at,  # backend-supplied draft-ready hook (§2c)
            "title": title,                  # §5a lens inputs
            "target_branch": target_branch,
            "repo": repo,                    # PR ids repeat across repos
        },
        "comments": comments if comments is not None else [],
        "activity": activity if activity is not None else [],
        "diffstat": diff if diff is not None else diffstat(),
        "enrichment": enrichment or {},
    }


# ── config defaults (mirrors spec so tests have one source of truth) ─────────
DEFAULT_SIZE_BANDS = [
    {"name": "trivial", "max": 50}, {"name": "small", "max": 150},
    {"name": "medium", "max": 300}, {"name": "large", "max": 600},
    {"name": "xl", "max": 1200}, {"name": "huge", "max": None},
]


def cfg(**overrides):
    """A config dict over documented spec defaults (§2a K=1, §3 stall=48, …)."""
    base = {
        "required_approvals": 1,          # §2a K
        "size_bands": DEFAULT_SIZE_BANDS,  # §2f
        "stall_hours": 48,                 # §3
        "exclude_weekends": False,         # §2d off by default
        "weekend_window": (0, 0),          # (start_hour, end_hour) when enabled
        "bots": {"force_bot": [], "force_human": []},  # §2h
        "cadence": None,                   # §2g not configured by default
        "epsilon_hours": 1,                # §6 head-to-head draw band
    }
    base.update(overrides)
    return base
