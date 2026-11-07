"""Shared fixtures for the review-bunching harness (spec §17).

Test data only, not production symbols. Dates sit in October 2026: Oct 1 is a
Thursday, Oct 5 a Monday. The default diffstat is 60 lines, so a significant push
(min(5% of PR lines, 50)) is 3 lines: SMALL pushes stay under it, SIG pushes reach it.
"""

from retroscope.records import ForgeRecord

from _builders import comment, neutral_record, push

WINDOW = ("2026-10-01", "2026-10-31")
SNAPSHOT = "2026-11-07T12:00:00Z"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
SMALL = 1
SIG = 10

NOT_BUILT = "bunching (§17) not implemented"


def z(day, hh=10, mm=0, month=10):
    """A UTC instant in 2026 (October by default)."""
    return f"2026-{month:02d}-{day:02d}T{hh:02d}:{mm:02d}:00Z"


def pr(pid, opened, comments=(), activity=(), author="author", state="OPEN",
       merged_on=None, author_is_bot=False, since=None, ready_at=None, arm=True):
    """A ForgeRecord. `arm` adds a 1-line author push at opening, so reviewers start
    armed (§3) without that push counting as a significant author push (17f)."""
    acts = [push(author, opened, lines_added=SMALL, is_bot=author_is_bot)] if arm else []
    acts += list(activity)
    # readable string labels in tests; the record model wants integer ids
    ids = {c["id"]: n for n, c in enumerate(comments, start=1)}
    comments = [{**c, "id": ids[c["id"]],
                 "parent_id": ids.get(c["parent_id"], c["parent_id"])} for c in comments]
    d = neutral_record(id=str(pid), author=author, state=state, created_on=opened,
                       merged_on=merged_on, comments=list(comments), activity=acts,
                       fetched_at=SNAPSHOT, ready_at=ready_at)
    d["metadata"]["author"]["is_bot"] = author_is_bot
    if since is not None:
        d["since"] = since
    return ForgeRecord.model_validate(d)


def rc(cid, ts, who="rev", **kw):
    """A reviewer comment (anyone but the PR author)."""
    return comment(str(cid), who, ts, **kw)


def row(block, day, section="human"):
    """One weekday row of a section's weekday series."""
    rows = {r["day"]: r for r in block[section]["weekdays"]}
    return rows[day]


def wait_row(block, day, section="human"):
    rows = {r["day"]: r for r in block[section]["wait_by_opening_day"]}
    return rows[day]


# reviewer-derived effort fields are null on a reviewer-idle day; rework_after_gap
# counts author pushes, so it is always an int (17h)
ZERO_EFFORT = {
    "prs_touched": None, "comments_per_pr": None, "thread_depth_median": None,
    "engagements_followed_through": None, "follow_through_share": None,
    "rework_after_gap": 0, "length_median": None, "length_q1": None,
    "length_q3": None, "length_bands": None,
}


def _zero_row(day, occurrences, bot=False):
    return {
        "day": day, "occurrences": occurrences, "release_offset": None,
        "reviewer": {"comments": 0, "engagements": 0, "approval_events": 0,
                     "share_of_comments": None, "share_of_engagements": None},
        "merges": 0,
        # 17j: no author control on bot-authored PRs
        "author": None if bot else {"comments": 0, "engagements": 0, "pushes": 0},
        "effort": dict(ZERO_EFFORT),
    }


def zero_section(occ, bot=False):
    """The section a window with no activity gives (17l: all zeros)."""
    return {
        "weekdays": [_zero_row(d, occ[d], bot) for d in DAYS],
        "approval_merge": {
            "approved_merged": 0, "approved_unmerged": 0,
            "unapproved_merged": 0, "unapproved_unmerged": 0, "merge_rate": None,
            "prs": {"approved_merged": [], "approved_unmerged": [],
                    "unapproved_merged": [], "unapproved_unmerged": []},
            "still_open": {"approved_merged": 0, "approved_unmerged": 0,
                           "unapproved_merged": 0, "unapproved_unmerged": 0},
            "long_open": {"older_than_days": 30, "n": 0, "prs": []},
        },
        "wait_by_opening_day": [
            {"day": d, "opened": 0, "wait_p50_h": None, "wait_p90_h": None,
             "seen_within_1d": None, "seen_within_3d": None, "still_waiting": None}
            for d in DAYS],
        "first_engagements": {d: 0 for d in DAYS},
    }


OCT_OCCURRENCES = {"mon": 4, "tue": 4, "wed": 4, "thu": 5, "fri": 5, "sat": 5, "sun": 4}


def empty_block(**over):
    """The whole block for WINDOW with no activity, default config."""
    block = {
        "window": {"from": WINDOW[0], "to": WINDOW[1],
                   "weekday_occurrences": dict(OCT_OCCURRENCES)},
        "timezone": "UTC", "timezone_source": "default",
        "release_day": None, "release_day_source": "none",
        "pre_window_skipped": 0,
        "follow_through_approximate": False,
        "human": zero_section(OCT_OCCURRENCES),
        "bot_prs": zero_section(OCT_OCCURRENCES, bot=True),
    }
    block.update(over)
    return block
