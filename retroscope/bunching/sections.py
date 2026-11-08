"""Per-section accumulators for the bunching block (§17d-17k).

A Section takes PREvents one record at a time and keeps only counts and small
per-weekday value lists (lengths, depths, waits), never records. `finish()` emits
the section dict: weekday series with effort, approval x merge (+ long_open), wait
by opening weekday and first engagements. Shares are over the section's own totals;
nothing is keyed by person.
"""

from __future__ import annotations

from collections import defaultdict

from retroscope import stats, timeutil

from retroscope.bunching import calendar
from retroscope.bunching.calendar import DAYS

_CELLS = ("approved_merged", "approved_unmerged", "unapproved_merged",
          "unapproved_unmerged")
_P90_MIN_SEEN = 10


def length_band(length, config):
    bands = config.bunching.length_bands
    if length < bands.sparse_below:
        return "sparse"
    if length > bands.verbose_above:
        return "verbose"
    return "standard"


def _share(n, total):
    return None if not total else n / total


class Section:
    def __init__(self, bot):
        self.bot = bot
        self.comments = defaultdict(int)
        self.engagements = defaultdict(int)
        self.followed = defaultdict(int)
        self.approvals = defaultdict(int)
        self.merges = defaultdict(int)
        self.rework = defaultdict(int)
        self.touched = defaultdict(set)          # weekday -> {(pr_key, date)}
        self.lengths = defaultdict(list)
        self.depths = defaultdict(list)
        self.author = {k: defaultdict(int) for k in ("comments", "engagements", "pushes")}
        self.waits = defaultdict(list)           # opening weekday -> [hours]
        self.opened = defaultdict(int)
        self.waiting = defaultdict(int)
        self.first_looks = defaultdict(int)
        self.cells = {c: [] for c in _CELLS}     # cell -> [pr_key]
        self.cells_open = defaultdict(int)
        self.closed_merged = 0
        self.closed_declined = 0
        self.long_open = []                      # (created instant, age_days, pr_key)

    def add(self, ev):
        wd = calendar.weekday
        for d, length in ev.reviewer_comments:
            self.comments[wd(d)] += 1
            self.lengths[wd(d)].append(length)
        for d, ft in ev.engagements:
            self.engagements[wd(d)] += 1
            self.followed[wd(d)] += ft
        for d in ev.approvals:
            self.approvals[wd(d)] += 1
        for d in ev.reviewer_days:
            self.touched[wd(d)].add((ev.pr_key, d))
        for d, depths in ev.thread_depths.items():
            self.depths[wd(d)].extend(depths)
        for d in ev.rework:
            self.rework[wd(d)] += 1
        if ev.merge:
            self.merges[wd(ev.merge)] += 1
        for key, days in (("comments", ev.author_comments),
                          ("engagements", ev.author_engagements),
                          ("pushes", ev.author_pushes)):
            for d in days:
                self.author[key][wd(d)] += 1
        if ev.cohort:
            self._add_cohort(ev.pr_key, ev.cohort)

    def _add_cohort(self, key, c):
        self.opened[c.opening_day] += 1
        if c.wait_hours is None:
            self.waiting[c.opening_day] += 1
        else:
            self.waits[c.opening_day].append(c.wait_hours)
        if c.first_look_day:
            self.first_looks[c.first_look_day] += 1
        cell = (("approved_" if c.approved else "unapproved_")
                + ("merged" if c.merged else "unmerged"))
        self.cells[cell].append(key)
        if c.open_at_snapshot:
            self.cells_open[cell] += 1
        self.closed_merged += c.merged
        self.closed_declined += c.declined
        if c.open_at_snapshot and c.age_days is not None:
            self.long_open.append((timeutil.parse(c.created_on), c.age_days, key))

    # ── output ───────────────────────────────────────────────────────────────
    def finish(self, config, occurrences, pr_id):
        total_c = sum(self.comments.values())
        total_e = sum(self.engagements.values())
        weekdays = []
        for day in DAYS:
            weekdays.append({
                "day": day, "occurrences": occurrences[day],
                "release_offset": calendar.release_offset(day, config.release_day),
                "reviewer": {
                    "comments": self.comments[day],
                    "engagements": self.engagements[day],
                    "approval_events": self.approvals[day],
                    "share_of_comments": _share(self.comments[day], total_c),
                    "share_of_engagements": _share(self.engagements[day], total_e),
                },
                "merges": self.merges[day],
                "author": None if self.bot else {
                    k: self.author[k][day] for k in ("comments", "engagements", "pushes")},
                "effort": self._effort(day, config),
            })
        return {
            "weekdays": weekdays,
            "approval_merge": self._approval_merge(config, pr_id),
            "wait_by_opening_day": [self._wait_row(day, config) for day in DAYS],
            "first_engagements": {day: self.first_looks[day] for day in DAYS},
        }

    def _effort(self, day, config):
        touched = len(self.touched[day])
        effort = {
            "prs_touched": None, "comments_per_pr": None, "thread_depth_median": None,
            "engagements_followed_through": None, "follow_through_share": None,
            "rework_after_gap": self.rework[day],
            "length_median": None, "length_q1": None, "length_q3": None,
            "length_bands": None,
        }
        if not touched:                    # reviewer-idle weekday: nothing to measure
            return effort
        lengths = self.lengths[day]
        effort.update(
            prs_touched=touched,
            comments_per_pr=self.comments[day] / touched,
            thread_depth_median=stats.median(self.depths[day]),
            engagements_followed_through=self.followed[day],
            follow_through_share=_share(self.followed[day], self.engagements[day]),
            length_median=stats.percentile(lengths, 50),
            length_q1=stats.percentile(lengths, 25),
            length_q3=stats.percentile(lengths, 75),
        )
        if lengths:
            bands = [length_band(n, config) for n in lengths]
            effort["length_bands"] = {b: bands.count(b) / len(bands)
                                      for b in ("sparse", "standard", "verbose")}
        return effort

    def _approval_merge(self, config, pr_id):
        days = config.bunching.long_open_days
        old = sorted((t, key) for t, age, key in self.long_open if age > days)
        closed = self.closed_merged + self.closed_declined
        return {
            **{c: len(self.cells[c]) for c in _CELLS},
            "merge_rate": _share(self.closed_merged, closed),
            "prs": {c: [pr_id(k) for k in self.cells[c]] for c in _CELLS},
            "still_open": {c: self.cells_open[c] for c in _CELLS},
            "long_open": {"older_than_days": days, "n": len(old),
                          "prs": [pr_id(k) for _t, k in old]},
        }

    def _wait_row(self, day, config):
        opened, waits = self.opened[day], self.waits[day]
        row = {"day": day, "opened": opened,
               "wait_p50_h": stats.percentile(waits, 50),
               "wait_p90_h": (stats.percentile(waits, 90)
                              if len(waits) >= _P90_MIN_SEEN else None)}
        for n in config.bunching.seen_within_days:
            row[f"seen_within_{n}d"] = _share(sum(w <= n * 24 for w in waits), len(waits))
        row["still_waiting"] = self.waiting[day] if opened else None
        return row
