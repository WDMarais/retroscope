"""Who pushed, who closed — the provisional §1h readings (LEAF).

The data (every push with its pusher, force-pushes, the terminal actor) is kept on
the record; these are the current interpretations of it, in one place so a changed
reading is one edit:
  - an AUTHOR push (the PR author's own, not a merge from base) is the author
    iterating — the only push that arms reviewers, voids approvals, opens rounds;
  - any other push is landing/assisting work (still activity, never iteration).
"""

from __future__ import annotations


def is_author_push(event, author_id) -> bool:
    return (event.type == "push" and not event.is_merge_from_base
            and event.actor.id == author_id)


def maintainer_pushes(record) -> int:
    """Non-author, non-bot, non-base pushes."""
    author_id = record.metadata.author.id
    return sum(1 for e in record.activity
               if e.type == "push" and not e.is_merge_from_base
               and not e.actor.is_bot and e.actor.id != author_id)


def push_history_lost(record) -> bool:
    """Pushes read off commits AND the branch was force-pushed: the push timings
    rest on rewritten commit dates. Runs-sourced pushes survive a rewrite."""
    return (record.metadata.push_source == "commits"
            and any(e.type == "force_push" for e in record.activity))


def rejected_by(record) -> str | None:
    """"bot" | "person" for a DECLINED PR's closer; None when merged/open or the
    closer is unknown (terminal state_change without an actor id)."""
    if record.metadata.state != "DECLINED":
        return None
    closes = [e for e in record.activity
              if e.type == "state_change" and e.to_state == "DECLINED"]
    if not closes:
        return None
    actor = closes[-1].actor
    if actor.is_bot:
        return "bot"
    return "person" if actor.id else None
