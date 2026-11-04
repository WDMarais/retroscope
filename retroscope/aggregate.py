"""Cross-PR aggregation + misinference flagging (§5, §16).

Late aggregation over RETAINED per-PR rows: durations roll up into `Distribution`s
(never a bare mean), reviewer windows roll up into `by_reviewer` (bots separated,
never ranked in). Rate denominators are **live windows (total − stalled)**
(ARCHITECTURE decision 2). All stat math goes through `stats.py` — the DuckDB seam.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass

from retroscope import stats
from retroscope.config import load_config
from retroscope.metrics import relational
from retroscope.records import (AggregateMetrics, AuthorRollup, BotRollup,
                                Correlation, LensBucket, MisinferenceWarning,
                                ReviewerRollup)

# Duration fields promoted to distributions in the aggregate surface.
_DURATION_FIELDS = [
    "queue_hours", "active_review_hours", "release_wait_hours", "service_hours",
    "time_to_approval_hours", "cycle_open_to_merge_hours",
]


def _pr_key(p):
    """A PR's identity in a pooled cohort: numbers repeat across repos."""
    return (p.repo, p.id)


def distribution(values):
    """{median, p90, mean, n, tail_dominance_flag} — never a bare mean (§5)."""
    return stats.distribution(values)


def survival(durations, censored):
    """Kaplan–Meier {median, p90, *_reached, n, n_censored} — keeps lower bounds (§5)."""
    return stats.survival(durations, censored)


def aggregate(pr_metrics_iter, config) -> AggregateMetrics:
    config = load_config(config)
    prs = list(pr_metrics_iter)
    agg = _aggregate(prs, config)
    agg.by_lens = {name: _by_lens(prs, name, config) for name in config.lenses}
    return agg


def _by_lens(prs, name, config):
    """§5a: one tier-1 block per label, each exactly `aggregate` over that subset
    alone (a partition — every PR in one bucket). No per-person rows: inside a
    small bucket they are close to identifying (§"Output granularity")."""
    groups = defaultdict(list)
    for p in prs:
        groups[p.lenses[name]].append(p)
    # a bucket of a size-band lens is one band by construction — that warning
    # would restate the grouping, not caveat the numbers
    tautological = {"SIZE_BAND_COLLAPSE"} if config.lenses[name].value == "size_band" \
        else set()
    buckets = {}
    for label, members in sorted(groups.items()):
        sub = _aggregate(members, config)
        buckets[label] = LensBucket(
            summary=sub.summary, state_distribution=sub.state_distribution,
            distributions=sub.distributions, survival=sub.survival,
            censored_fraction=sub.censored_fraction,
            warnings=[w for w in sub.warnings if w.code not in tautological])
    return buckets


def _aggregate(prs, config) -> AggregateMetrics:
    """The cohort aggregate over `prs`, without the lens breakdown."""

    state_distribution = dict(Counter(p.state for p in prs))
    shape_distribution = dict(Counter(p.shape for p in prs))

    distributions = {
        f: stats.distribution([getattr(p, f) for p in prs if getattr(p, f) is not None])
        for f in _DURATION_FIELDS
    }

    merged = [p for p in prs if p.state == "MERGED"]
    approved = [p for p in merged if p.has_approval]
    approval_coverage = (len(approved) / len(merged)) if merged else None
    approval_miss_count = len(merged) - len(approved)

    by_reviewer = _by_reviewer(prs)
    by_author = _by_author(prs)
    bot_engagement = _bot_engagement(prs)
    correlations = _correlations(prs)
    rel = _relational(prs, config)

    # ── misinference-flag inputs (§16): populate the fields flag_misinferences reads,
    # then run the pass so `.warnings` carries the caveats WITH the aggregate (§16 —
    # the caveat travels beside the number). Without this the flag reader — fully
    # tested against doubles — never sees production data and every guard stays dark.
    size_band_distribution = dict(Counter(p.size_band for p in prs if p.size_band))

    # per duration stat: fraction of its observations that are censored — the clock
    # still running at snapshot (per stat, not per PR: an open PR's ended queue is a
    # complete observation). A censored observation is a lower bound, so a high
    # fraction means the stat understates the true wait (HIGH_CENSORED reads this).
    # The same per-stat censorship feeds a Kaplan–Meier estimate, so a stat can be
    # read with its lower bounds counted in rather than dropped or taken as final.
    censored_fraction = {}
    survival = {}
    for f in _DURATION_FIELDS:
        obs = [p for p in prs if getattr(p, f) is not None]
        flags = [f in p.censored_stats for p in obs]
        if obs:
            censored_fraction[f] = sum(flags) / len(obs)
        survival[f] = stats.survival([getattr(p, f) for p in obs], flags)

    # bot share of comment volume: bot comments over bot + non-author human comments.
    # >0.5 → BOT_DOMINATES (human review signal diluted).
    bot_comments = sum(sum((p.bot_comment_counts or {}).values()) for p in prs)
    human_comments = sum(p.non_author_comments for p in prs)
    total_comments = bot_comments + human_comments
    bot_comment_fraction = (bot_comments / total_comments) if total_comments else None

    # §1h who closed / who landed — in summary so every lens bucket carries them
    declined = [p for p in prs if p.state == "DECLINED"]
    summary = {
        "n_prs": len(prs),
        "n_merged": len(merged),
        "approval_coverage": approval_coverage,
        "rejected_by": {k: sum(1 for p in declined if (p.rejected_by or "unknown") == k)
                        for k in ("person", "bot", "unknown")},
        "maintainer_push_rate": (sum(1 for p in merged if p.maintainer_pushes) / len(merged)
                                 if merged else None),
        "push_history_lost_rate": (sum(1 for p in prs if p.push_history_lost) / len(prs)
                                   if prs else None),
        "push_source": {k: sum(1 for p in prs if (p.push_source or "none") == k)
                        for k in ("runs", "commits", "none")},
    }

    agg = AggregateMetrics(
        state_distribution=state_distribution,
        shape_distribution=shape_distribution,
        distributions=distributions,
        by_reviewer=by_reviewer,
        bot_engagement=bot_engagement,
        correlations=correlations,
        approval_coverage=approval_coverage,
        approval_miss_count=approval_miss_count,
        by_author=by_author,
        size_band_distribution=size_band_distribution,
        censored_fraction=censored_fraction,
        survival=survival,
        bot_comment_fraction=bot_comment_fraction,
        cadence_configured=bool(config.cadence),
        summary=summary,
        author_share=rel["author_share"],
        seeder_feeder=rel["seeder_feeder"],
        head_to_head=rel["head_to_head"],
        scrutiny=rel["scrutiny"],
        longitudinal=rel["longitudinal"],
        prs=prs,
    )
    agg.warnings = flag_misinferences(
        agg, rules=getattr(config, "misinference_rules", None))
    return agg


def _bot_engagement(prs):
    """Bots surfaced SEPARATELY from human reviewers (§2h): a per-bot tally of live
    comments and PRs engaged, rolled up from each PR's bot_comment_counts. Never
    ranked into by_reviewer."""
    comment_count = defaultdict(int)
    prs_engaged = defaultdict(int)
    for p in prs:
        for bot_id, count in (p.bot_comment_counts or {}).items():
            comment_count[bot_id] += count
            prs_engaged[bot_id] += 1
    return [BotRollup(id=bot_id, comment_count=comment_count[bot_id],
                      prs_engaged=prs_engaged[bot_id])
            for bot_id in comment_count]


def _correlations(prs):
    """Named correlations carrying method + n (§7). size_vs_latency ranks PR size
    against time-to-merge (Spearman — rank-based, robust to the heavy latency tail).
    Undefined (constant input / n<2) → value None, never a fabricated 0.0.
    Completed cycles only: an open PR's lower bound would rank as a real duration."""
    pairs = [(p.lines_changed, p.cycle_open_to_merge_hours) for p in prs
             if p.lines_changed is not None and p.cycle_open_to_merge_hours is not None
             and "cycle_open_to_merge_hours" not in p.censored_stats]
    xs = [x for x, _ in pairs]
    ys = [y for _, y in pairs]
    s = stats.spearman(xs, ys)
    return {"size_vs_latency": Correlation(
        value=s["value"], method=s["method"], n=s["n"])}


def _by_reviewer(prs):
    windows = defaultdict(list)      # reviewer id → [ResponseWindow]
    loc = defaultdict(list)          # reviewer id → [lines_changed per distinct PR]
    seen_pr = defaultdict(set)       # reviewer id → {pr_id}
    for p in prs:
        for w in p.reviewer_windows:
            # bots never produce a window (reaction never arms them, §3), so no
            # bot filter is needed here — bot signal lives in bot_engagement.
            windows[w.reviewer].append(w)
            if _pr_key(p) not in seen_pr[w.reviewer]:
                seen_pr[w.reviewer].add(_pr_key(p))
                loc[w.reviewer].append(p.lines_changed)

    rollups = []
    for rid, ws in windows.items():
        resolved = [w.hours for w in ws if w.close_reason == "resolved" and w.hours is not None]
        live = [w for w in ws if not w.stalled]
        superseded = [w for w in live if w.close_reason in ("superseded", "declined")]
        censored = [w for w in live if w.close_reason == "censored"]
        loc_dist = stats.distribution(loc[rid])
        rollups.append(ReviewerRollup(
            id=rid,
            median_response_hours=stats.median(resolved),
            p90_response_hours=stats.percentile(resolved, 90),
            unresolved_rate=(len(censored) / len(live)) if live else None,
            superseded_rate=(len(superseded) / len(live)) if live else None,
            reviewed_loc=sum(loc[rid]),
            reviewed_loc_median=loc_dist.median,
            reviewed_loc_p90=loc_dist.p90,
            reviewed_loc_mean=loc_dist.mean,
            prs_reviewed=len(seen_pr[rid]),
        ))
    return rollups


def _by_author(prs):
    """Author-response rollup (§4) — the mirror of _by_reviewer, keyed by PR author.
    Response hours come from each PR's author_timeline (armed by an unanswered
    reviewer comment/changes_requested, disarmed by the author's next push/reply);
    dead time is retained as dormant_hours, never excluded. No bot filter: a
    bot-authored PR is rare and still an authorship fact, so it rolls up here."""
    windows = defaultdict(list)      # author id → [AuthorWindow]
    authored = defaultdict(set)      # author id → {pr_id}
    states = defaultdict(Counter)    # author id → Counter(state)
    is_bot = {}                      # author id → bot flag (from any of their PRs)
    for p in prs:
        aid = p.author
        authored[aid].add(_pr_key(p))
        states[aid][p.state] += 1
        is_bot[aid] = is_bot.get(aid, False) or p.author_is_bot
        if p.author_timeline is not None:
            windows[aid].extend(p.author_timeline.timeline)

    rollups = []
    for aid, cnt in authored.items():
        ws = windows[aid]
        resolved = [w.hours for w in ws if w.resolved and w.hours is not None]
        dormant = [w.dormant_hours for w in ws if w.dormant_hours is not None]
        rollups.append(AuthorRollup(
            id=aid,
            is_bot=is_bot.get(aid, False),
            median_response_hours=stats.median(resolved),
            p90_response_hours=stats.percentile(resolved, 90),
            dormant_hours=(sum(dormant) if dormant else None),
            authored_count=len(cnt),
            state_counts=dict(states[aid]),
        ))
    return rollups


@dataclass
class _PersonCounts:
    """Projected person row for seeder/feeder: reviewed vs authored PR COUNTS.
    relational.seeder_feeder_balance reads `.person/.reviewed_prs/.authored_prs`."""
    person: str
    reviewed_prs: int
    authored_prs: int


@dataclass
class _RelWindow:
    """A reviewer window WIDENED with the PR id + author, the shape head_to_head
    (`.pr_id/.reviewer/.hours`) and scrutiny_ratio (`.reviewer/.author/.hours`)
    consume. The shared ResponseWindow carries neither the PR id nor the author
    (it lives inside a PR's row), so the aggregate attaches them here.

    `hours` here is the RESPONSE latency, or None when the reviewer never
    responded (armed ≠ reviewed). reaction.py sets `hours` on every window — even
    superseded/censored/stalled ones get an arm→terminal span — but the relational
    module's contract (its `_responded` check, its test doubles) reads `hours=None`
    as "mute". So this projection nulls the latency of any non-resolved window,
    which is exactly what makes a silent-but-armed reviewer read as a mute."""
    pr_id: str
    reviewer: str
    author: str
    hours: float | None


def _relational(prs, config):
    """§6 second-order / relational metrics — the aggregate home for relational.py.

    The relational functions consume shapes the shared contract doesn't carry, so
    this projects the retained per-PR rows into them, calls each function, and
    flattens the module-local result dataclasses to plain JSON (they stay out of
    records.py by design). Bots are excluded from the person cohort — a bot is never
    ranked as a reviewer (§2h), so it has no place in the author↔reviewer balance.
    """
    # author-share of the service window, per PR → one distribution. None shares
    # (no service window, or an unblocked author) drop out — "0% of nothing" is
    # undefined, not zero, so it must not sink the distribution toward 0.
    shares = [s for s in (relational.author_share(p) for p in prs) if s is not None]
    author_share = stats.distribution(shares) if shares else None

    # person cohort: distinct reviewed-PR and authored-PR counts per human.
    # "reviewed" counts a PR only when the reviewer actually RESPONDED on it
    # (a resolved window), never merely being armed/requested — armed ≠ reviewed.
    # Counting arms would inflate reviewed_prs, inflate the derived K (cohort mean
    # reviewers/PR), and hand a silent reviewer seeder credit for work never done.
    reviewed = defaultdict(set)
    authored = defaultdict(set)
    is_bot = {}
    for p in prs:
        authored[p.author].add(_pr_key(p))
        is_bot[p.author] = is_bot.get(p.author, False) or p.author_is_bot
        for w in p.reviewer_windows:
            if w.resolved:
                reviewed[w.reviewer].add(_pr_key(p))
    people = sorted(set(reviewed) | set(authored))
    rows = [_PersonCounts(person=pid, reviewed_prs=len(reviewed[pid]),
                          authored_prs=len(authored[pid]))
            for pid in people if not is_bot.get(pid, False)]
    seeder_feeder = [asdict(r) for r in relational.seeder_feeder_balance(rows)]

    # widen every reviewer window with its PR id + author for the pairwise metrics.
    # A non-resolved window (superseded/censored/stalled/declined) still means the
    # reviewer was ARMED on the PR — it belongs in head_to_head's shared count — but
    # it is not a response, so its latency is nulled (armed ≠ reviewed): head_to_head
    # then scores the silent reviewer as a mute, and scrutiny medians count real
    # responses only. This matches the relational module's `hours=None` mute contract.
    widened = [_RelWindow(pr_id=_pr_key(p), reviewer=w.reviewer, author=p.author,
                          hours=(w.hours if w.resolved else None))
               for p in prs for w in p.reviewer_windows]
    head_to_head = [{"a": a, "b": b, **asdict(pair)}
                    for (a, b), pair in relational.head_to_head(
                        widened, config.epsilon_hours).items()]

    # scrutiny (leave-one-author-out), per (reviewer, target author). Bounded to
    # DEFINED ratios — the reviewer must have responded both on the target's PRs and
    # off them — so the reviewer×author matrix never fans out into null rows. Tier-3.
    per_reviewer = defaultdict(list)
    for w in widened:
        per_reviewer[w.reviewer].append(w)
    scrutiny = []
    for reviewer, ws in sorted(per_reviewer.items()):
        for target in sorted({w.author for w in ws if w.hours is not None}):
            row = relational.scrutiny_ratio(ws, target)
            if row.ratio is not None:
                scrutiny.append({**asdict(row), "target_author": target})

    # month-bucketed iteration trend. NOTE per-PR iteration_hours is not yet
    # populated upstream, so p90_h reads None until that input is wired; the month
    # bucketing + same-day/fast rate machinery is exercised regardless.
    longitudinal = {m: asdict(b)
                    for m, b in relational.longitudinal_trend(prs).items()}

    return {"author_share": author_share, "seeder_feeder": seeder_feeder,
            "head_to_head": head_to_head, "scrutiny": scrutiny,
            "longitudinal": longitudinal}


def flag_misinferences(aggregate, rules=None):
    """[MisinferenceWarning] — 7 default flags + user rules (§16).

    Each flag fires when a single-field stat is commonly MISREAD, and the warning
    travels WITH the aggregate (never to stderr) so a downstream reader sees the
    caveat beside the number. Reads every field via `getattr` with a default, so it
    works on the real AggregateMetrics DTO and on a test double alike. User rules
    carry a `condition(aggregate) -> bool` predicate and emit the same warning shape.
    """
    warnings = []
    dists = getattr(aggregate, "distributions", {}) or {}

    # TAIL_HEAVY — per stat: the mean is pulled well above the median by a heavy tail
    # (or the distribution flagged it itself). Read the median, not the mean.
    for stat, d in dists.items():
        median = getattr(d, "median", None)
        mean = getattr(d, "mean", None)
        heavy = getattr(d, "tail_dominance_flag", False) or (
            median is not None and mean is not None and median > 0 and mean > 2 * median)
        if heavy:
            warnings.append(MisinferenceWarning(
                code="TAIL_HEAVY", stat=stat,
                message=(f"{stat}: mean is pulled well above the median by a heavy tail "
                         f"— read the median, not the mean"),
                check=[stat]))

    # LOW_N — small sample: the median/p90 are unstable. An empty distribution (n=0)
    # has no stats to misread, so it doesn't count.
    low_n = [s for s, d in dists.items() if 0 < (getattr(d, "n", 0) or 0) < 10]
    if low_n:
        warnings.append(MisinferenceWarning(
            code="LOW_N", stat=low_n[0],
            message="small sample (n<10): distribution stats are unstable",
            check=low_n))

    # HIGH_CENSORED — per stat: >30% of observations are censored (still-open PRs), so
    # a completed-only stat understates the true wait.
    for stat, frac in (getattr(aggregate, "censored_fraction", {}) or {}).items():
        if frac is not None and frac > 0.30:
            warnings.append(MisinferenceWarning(
                code="HIGH_CENSORED", stat=stat,
                message=(f"{stat}: over 30% of observations are censored (still open) — "
                         f"its distribution understates the true wait; read survival.{stat} "
                         f"(Kaplan–Meier) instead"),
                check=[stat]))

    # LOW_APPROVAL_COVERAGE — <70% of PRs carry a recorded approval.
    coverage = getattr(aggregate, "approval_coverage", None)
    if coverage is not None and coverage < 0.70:
        warnings.append(MisinferenceWarning(
            code="LOW_APPROVAL_COVERAGE", stat="approval_coverage",
            message="under 70% approval coverage — approval-based metrics are partial",
            check=["approval_coverage"]))

    # BOT_DOMINATES — bots author >50% of comments, diluting human review signal.
    bot_frac = getattr(aggregate, "bot_comment_fraction", None)
    if bot_frac is not None and bot_frac > 0.50:
        warnings.append(MisinferenceWarning(
            code="BOT_DOMINATES", stat="bot_comment_fraction",
            message="bots author over half the comments — human review signal is diluted",
            check=["bot_comment_fraction"]))

    # SIZE_BAND_COLLAPSE — every PR fell in one size band, so cross-size comparison
    # is meaningless.
    bands = getattr(aggregate, "size_band_distribution", {}) or {}
    if len([b for b, c in bands.items() if c]) == 1:
        warnings.append(MisinferenceWarning(
            code="SIZE_BAND_COLLAPSE", stat="size_band_distribution",
            message="all PRs fall in one size band — cross-size comparison is meaningless",
            check=["size_band_distribution"]))

    # NO_CADENCE — a release wait is observed (n>0) but no cadence is configured, so
    # the wait has no release rhythm to be judged against.
    if any("release_wait" in s and (getattr(d, "n", 0) or 0) > 0
           for s, d in dists.items()) and not getattr(
            aggregate, "cadence_configured", False):
        warnings.append(MisinferenceWarning(
            code="NO_CADENCE", stat="release_wait_hours",
            message=("release-wait reported without a configured cadence — the wait has "
                     "no release rhythm to be judged against"),
            check=["release_wait_hours"]))

    # user rules — same warning shape; a raising predicate is treated as not-fired.
    for rule in (rules or []):
        try:
            fired = rule["condition"](aggregate)
        except Exception:
            fired = False
        if fired:
            warnings.append(MisinferenceWarning(
                code=rule["code"], stat=rule.get("stat"),
                message=rule.get("message", ""), check=list(rule.get("check", []))))

    return warnings
