"""Author-response mirror — P6 (§4).

The arm/disarm model pointed at the author, deliberately ASYMMETRIC with §3:
- a reviewer live comment or `changes_requested` ARMS the author; a bare approval
  does NOT (there is nothing to act on);
- the author's next push or reply DISARMS;
- ONE availability timeline — armed by the earliest unanswered reviewer comment, a
  reviewer flurry while already armed opens no new windows;
- NO stall excuse: dormant time stays IN the response time, flagged `dormant`;
- draft time stays CHARGED to the author (§2c asymmetry — NOT subtracted here);
- weekends ARE excluded when configured — the calendar, not the author, holds it.

Do not "restore symmetry" with §3 — it erases the dropped-ball case this surfaces.
"""

from __future__ import annotations

from collections.abc import Iterator

from retroscope import timeutil
from retroscope.config import load_config
from retroscope.records import AuthorArm, AuthorTimeline, AuthorWindow


def _terminal(record, now_ts):
    md = record.metadata
    if md.merged_on:
        return md.merged_on, "merged"
    if md.state == "DECLINED":
        declines = [e.timestamp for e in record.activity
                    if e.type == "state_change" and e.to_state == "DECLINED"]
        return (max(declines, key=timeutil.parse) if declines else now_ts), "declined"
    return now_ts, "open"


def author_arms(record, config, now=None) -> Iterator[AuthorArm]:
    """The §4 walk: one availability timeline for the author, arms in time order.
    A reviewer live comment or changes_requested arms (not a bare approval, not a
    bot, not the author); the author's next push or live reply disarms. An arm
    still open at the end has responded_at None."""
    load_config(config)
    author_id = record.metadata.author.id

    arms = ([c.created_on for c in record.comments
             if c.is_live and not c.is_bot and c.author.id != author_id]
            + [e.timestamp for e in record.activity
               if e.type == "changes_requested" and not e.actor.is_bot
               and e.actor.id != author_id])
    disarms = ([(e.timestamp, "push") for e in record.activity
                if e.type == "push" and e.actor.id == author_id]
               + [(c.created_on, "reply") for c in record.comments
                  if c.is_live and not c.is_bot and c.author.id == author_id])

    # arm sorts before disarm on a tie so a same-instant reply still closes the arm.
    events = ([(timeutil.parse(t), 0, "arm", (t, None)) for t in arms]
              + [(timeutil.parse(t), 1, "disarm", (t, k)) for t, k in disarms])
    events.sort(key=lambda x: (x[0], x[1]))

    armed = False
    arm_time = None
    for _t, _p, kind, (ts, disarm_kind) in events:
        if kind == "arm":
            if not armed:
                armed, arm_time = True, ts
        elif armed:  # disarm
            yield AuthorArm(armed_at=arm_time, responded_at=ts, kind=disarm_kind)
            armed, arm_time = False, None

    if armed:
        yield AuthorArm(armed_at=arm_time)


def author_windows(record, config, now=None) -> AuthorTimeline:
    config = load_config(config)
    md = record.metadata
    now_ts = now or md.fetched_at
    stall_hours = config.stall_hours
    weekend_win = config.weekend_window if config.exclude_weekends else None

    def span(a, b):
        """Hours a→b, weekends subtracted if configured, clamped ≥0. Draft is NOT
        subtracted — it stays charged to the author (§2c/§4)."""
        h = timeutil.hours_between(a, b)
        if h is None:
            return None
        if weekend_win:
            h -= timeutil.union_overlap_hours(
                a, b, timeutil.weekend_intervals(a, b, weekend_win))
        return max(0.0, h)

    windows = []
    for arm in author_arms(record, config, now):
        if arm.responded_at is not None:
            windows.append(_window(record, arm.armed_at, arm.responded_at, True,
                                   "resolved", stall_hours, span))
        else:  # open at terminal → the author still owes a response
            terminal, term_kind = _terminal(record, now_ts)
            reason = "censored" if term_kind == "open" else "superseded"
            windows.append(_window(record, arm.armed_at, terminal, False, reason,
                                   stall_hours, span))

    return AuthorTimeline(available=True, timeline=windows)


def _window(record, arm_time, end_ts, resolved, close_reason, stall_hours, span):
    hours = span(arm_time, end_ts)
    a, b = timeutil.parse(arm_time), timeutil.parse(end_ts)
    # dormant: dead-quiet window (no push, no live human comment strictly inside)
    # that outran the stall threshold. Retained and flagged, never excluded (§4).
    active_between = any(
        a < timeutil.parse(e.timestamp) < b
        for e in record.activity if e.type == "push")
    active_between = active_between or any(
        a < timeutil.parse(c.created_on) < b
        for c in record.comments if c.is_live and not c.is_bot)
    dormant = (not active_between) and hours is not None and hours > stall_hours
    return AuthorWindow(
        blocked_from=arm_time, hours=hours, resolved=resolved,
        dormant=dormant, dormant_hours=(hours if dormant else None),
        close_reason=close_reason)
