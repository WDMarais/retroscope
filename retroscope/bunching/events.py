"""One ForgeRecord -> the dated, classified events bunching counts (§17d-17k).

Weekday-series events are kept only when their local date falls in the window; the
walks behind them (§3 reviewer arms, §4 author arms, threads) run over the whole
record, so an engagement armed before the window is still one engagement. Per-PR
facts (wait, first look, the approval x merge cell) are filled for cohort PRs only:
created in the window and not narrowed (§12a). Bot handling reads the record's baked
`is_bot` flags; nothing here re-derives bots.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from retroscope import timeutil
from retroscope.metrics.author import author_arms
from retroscope.metrics.latency import compute_buckets, first_look
from retroscope.metrics.pushes import is_author_push
from retroscope.metrics.reaction import reviewer_arms
from retroscope.metrics.threads import threads

from retroscope.bunching import calendar


@dataclass
class CohortFacts:
    created_on: str
    opening_day: str                 # weekday of the ready instant, project tz
    wait_hours: float | None         # §2 queue to first look; None while waiting
    first_look_day: str | None       # weekday of the first look, any date
    approved: bool
    merged: bool
    declined: bool
    open_at_snapshot: bool
    age_days: float | None           # creation to snapshot; None without a snapshot


@dataclass
class PREvents:
    section: str                     # "human" | "bot_prs"
    pr_key: tuple                    # (repo, id)
    reviewer_comments: list = field(default_factory=list)    # (date, length)
    engagements: list = field(default_factory=list)          # (date, followed_through)
    approvals: list = field(default_factory=list)            # date
    reviewer_days: set = field(default_factory=set)          # dates with reviewer activity
    thread_depths: dict = field(default_factory=dict)        # date -> [depth]
    rework: list = field(default_factory=list)               # date
    merge: date | None = None
    author_comments: list = field(default_factory=list)      # date
    author_engagements: list = field(default_factory=list)   # date
    author_pushes: list = field(default_factory=list)        # date
    cohort: CohortFacts | None = None


def _depths(comments):
    """Structural node depth (root = 1) of every comment, by id."""
    by_id = {c.id: c for c in comments}
    memo = {}

    def depth(c):
        chain, seen = [], set()
        while c.id not in memo:
            seen.add(c.id)
            chain.append(c)
            parent = by_id.get(c.parent_id)
            if parent is None or parent.id in seen:     # root, or a broken cycle
                memo[c.id] = 1
                chain.pop()
                break
            c = parent
        for node in reversed(chain):
            memo[node.id] = memo[by_id[node.parent_id].id] + 1
        return memo[chain[0].id] if chain else memo[c.id]

    return {c.id: depth(c) for c in comments}


def _follow_through(arms, pushes, days):
    """For each engaged arm, whether the author's next push followed it through:
    (followed list aligned with `arms`, rework push timestamps). The first author
    push strictly after the engagement's start follows it through when within
    `days` (inclusive, by instant); a later first push is rework after a gap."""
    limit = timedelta(days=days)
    push_ts = sorted((timeutil.parse(ts), ts) for ts in pushes)
    followed, rework = [], set()
    for arm in arms:
        start = timeutil.parse(arm.engaged_at)
        nxt = next((p for p in push_ts if p[0] > start), None)
        if nxt is None:
            followed.append(False)
        elif nxt[0] - start <= limit:
            followed.append(True)
        else:
            followed.append(False)
            rework.add(nxt[1])
    return followed, rework


_OPENING_SLACK = timedelta(minutes=10)   # §1h: a run this soon after open is the opening push


def _iterating_author_pushes(record):
    """Every author push after the opening push, whatever its size (17f). Pushes at
    or before open, and the first one within the §1h opening slack, open the PR."""
    md = record.metadata
    opened = timeutil.parse(md.created_on)
    later = sorted((t, e.timestamp) for e in record.activity
                   if is_author_push(e, md.author.id)
                   and (t := timeutil.parse(e.timestamp)) > opened)
    if later and later[0][0] <= opened + _OPENING_SLACK:
        later = later[1:]
    return [ts for _, ts in later]


def pr_events(record, config, window, zone) -> PREvents:
    md = record.metadata
    author_id = md.author.id
    bot_pr = md.author.is_bot
    ev = PREvents(section="bot_prs" if bot_pr else "human", pr_key=(md.repo, md.id))

    def day_in(ts):
        d = calendar.local_date(ts, zone)
        return d if calendar.in_window(d, window) else None

    def is_reviewer_comment(c):
        return c.is_live and not c.is_bot and c.author.id != author_id

    def is_reviewer_event(e):
        return (e.type in ("approval", "changes_requested") and not e.actor.is_bot
                and e.actor.id != author_id)

    # ── reviewer series ──────────────────────────────────────────────────────
    for c in record.comments:
        if is_reviewer_comment(c) and (d := day_in(c.created_on)):
            ev.reviewer_comments.append((d, len(c.content)))
            ev.reviewer_days.add(d)
    for e in record.activity:
        if is_reviewer_event(e) and (d := day_in(e.timestamp)):
            ev.reviewer_days.add(d)
            if e.type == "approval":
                ev.approvals.append(d)

    arms = [a for a in reviewer_arms(record, config, armed_from=record.since)
            if a.engaged_at is not None]
    if bot_pr:
        # a bot author's push re-arms reviewers but is never follow-through (17j)
        followed, rework = [False] * len(arms), set()
    else:
        pushes = [e.timestamp for e in record.activity if is_author_push(e, author_id)]
        followed, rework = _follow_through(arms, pushes,
                                           config.bunching.follow_through_days)
    for arm, ft in zip(arms, followed):
        if d := day_in(arm.engaged_at):
            ev.engagements.append((d, ft))
    ev.rework = [d for ts in rework if (d := day_in(ts))]

    # thread depth on a day: threads a reviewer commented in that day, at their
    # depth as of the end of that local day
    depth = _depths(record.comments)
    for nodes in threads(record):
        days = {d for c in nodes if is_reviewer_comment(c) and (d := day_in(c.created_on))}
        for d in days:
            end = calendar.end_of_local_day(d, zone)
            ev.thread_depths.setdefault(d, []).append(
                max(depth[c.id] for c in nodes if timeutil.parse(c.created_on) < end))

    if md.merged_on:
        ev.merge = day_in(md.merged_on)

    # ── author control (human PRs only) ──────────────────────────────────────
    if not bot_pr:
        ev.author_comments = [d for c in record.comments
                              if c.is_live and not c.is_bot and c.author.id == author_id
                              and (d := day_in(c.created_on))]
        ev.author_engagements = [d for a in author_arms(record, config)
                                 if a.responded_at and (d := day_in(a.responded_at))]
        ev.author_pushes = [d for ts in _iterating_author_pushes(record)
                            if (d := day_in(ts))]

    # ── cohort facts ─────────────────────────────────────────────────────────
    if record.since is None and calendar.in_window(
            calendar.local_date(md.created_on, zone), window):
        look = first_look(record, author_id)
        wait = compute_buckets(record, config).queue_hours if look else None
        declined = md.state == "DECLINED" and not md.merged_on
        merged = bool(md.merged_on)
        ev.cohort = CohortFacts(
            created_on=md.created_on,
            opening_day=calendar.weekday(
                calendar.local_date(timeutil.ready_at(record), zone)),
            wait_hours=wait,
            first_look_day=(calendar.weekday(calendar.local_date(look, zone))
                            if look else None),
            approved=any(e.type == "approval" and not e.actor.is_bot
                         and e.actor.id != author_id for e in record.activity),
            merged=merged,
            declined=declined,
            open_at_snapshot=not merged and not declined,
            age_days=(timeutil.hours_between(md.created_on, md.fetched_at) / 24.0
                      if md.fetched_at else None),
        )
    return ev
