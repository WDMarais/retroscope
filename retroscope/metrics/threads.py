"""Thread reconstruction + engagement signals — P6 (§2i).

A thread is a root (`parent_id is None`) plus all its descendants. A *turn* is a
contiguous same-author block within a thread, ordered by timestamp. Signals:

  max_thread_depth        structural node depth (root = 1); counts bot levels
  inter_turn_gaps_hours   gap between consecutive human turns (prev end → next start)
  re_engagement_count     a reviewer returning to a thread they'd already left
  author_context_comments the PR author's own root primers
  non_author_comments     live, non-bot, non-author comments (reviewer engagement)

Bots and author self-replies are excluded from *engagement* counting, but bot
replies still count structurally toward depth. Turns are sorted by timestamp
before gap analysis.
"""

from __future__ import annotations

from retroscope import stats, timeutil
from retroscope.config import load_config
from retroscope.records import ThreadSummary

_DEEP_THREAD_DEPTH = 4  # deep_thread when max_thread_depth exceeds this (§2i default)


def _is_root(c, by_id):
    """A root has no parent, or a parent missing from the record."""
    return c.parent_id is None or c.parent_id not in by_id


def _children(comments, by_id):
    children = {c.id: [] for c in comments}
    for c in comments:
        if not _is_root(c, by_id):
            children[c.parent_id].append(c)
    return children


def threads(record) -> list[list]:
    """Each thread (a root and all its descendants) as a list of its comments in
    time order; ties keep tree order (root, then depth-first). Threads follow
    their roots' order in the record; bot and dead comments are included."""
    comments = record.comments
    by_id = {c.id: c for c in comments}
    children = _children(comments, by_id)

    def collect(cid, acc):
        acc.append(by_id[cid])
        for k in children.get(cid, []):
            collect(k.id, acc)

    out = []
    for r in comments:
        if _is_root(r, by_id):
            nodes = []
            collect(r.id, nodes)
            out.append(sorted(nodes, key=lambda c: timeutil.parse(c.created_on)))
    return out


def analyze(record, config) -> ThreadSummary:
    load_config(config)
    author_id = record.metadata.author.id
    comments = record.comments
    by_id = {c.id: c for c in comments}
    children = _children(comments, by_id)
    all_threads = threads(record)
    thread_count = len(all_threads)

    # ── structural depth: node depth, root = 1, bots included ────────────────
    def depth(cid):
        kids = children.get(cid, [])
        return 1 + max((depth(k.id) for k in kids), default=0)

    max_thread_depth = max(
        (depth(c.id) for nodes in all_threads for c in nodes if _is_root(c, by_id)),
        default=0)

    # ── per-thread human turns → gaps + reviewer re-engagement ───────────────
    gaps = []
    re_engagement = 0

    for nodes in all_threads:
        # human, live comments only — bots don't take conversational turns
        humans = sorted(
            (c for c in nodes if c.is_live and not c.is_bot),
            key=lambda c: timeutil.parse(c.created_on))
        turns = []  # (author_id, start_iso, end_iso)
        for c in humans:
            if turns and turns[-1][0] == c.author.id:
                turns[-1] = (turns[-1][0], turns[-1][1], c.created_on)
            else:
                turns.append((c.author.id, c.created_on, c.created_on))

        for prev, nxt in zip(turns, turns[1:]):
            g = timeutil.hours_between(prev[2], nxt[1])
            if g is not None:
                gaps.append(g)

        # a reviewer with >1 turn in a thread came back after leaving it
        reviewer_turns = {}
        for who, _s, _e in turns:
            if who != author_id:
                reviewer_turns[who] = reviewer_turns.get(who, 0) + 1
        re_engagement += sum(max(0, n - 1) for n in reviewer_turns.values())

    author_context_comments = sum(
        1 for c in comments
        if c.is_live and _is_root(c, by_id) and c.author.id == author_id)
    non_author_comments = sum(
        1 for c in comments if c.is_live and not c.is_bot and c.author.id != author_id)

    gap_dist = stats.distribution(gaps)
    return ThreadSummary(
        thread_count=thread_count,
        max_thread_depth=max_thread_depth,
        deep_thread=max_thread_depth > _DEEP_THREAD_DEPTH,
        inter_turn_gaps_hours=gaps,
        mean_inter_turn_gap_hours=gap_dist.mean,
        p90_inter_turn_gap_hours=gap_dist.p90,
        re_engagement_count=re_engagement,
        author_context_comments=author_context_comments,
        non_author_comments=non_author_comments,
    )
