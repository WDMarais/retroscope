"""Second-order / relational metrics (§6).

NEW. Per-observation, late-aggregated: NONE is derivable from a median-collapsed
aggregate ("a ratio of medians is not the median of ratios"), which is why §5
retains per-PR / per-pair rows. Each metric is the most sensitive kind (named,
comparative), so every named/comparative result carries a hard "association, not
causation" caveat and its TIGHTEST output tier. The tier + caveat are behaviour
here (asserted by the suite), not decoration — confounders are the reader's
caveat, never a tool claim.

Result DTOs are LOCAL to this module (produced and consumed only here + display),
so they stay out of the shared `records.py` contract.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from retroscope import stats

# The one association caveat every named/comparative result carries (§6, §7 tone
# governance). Comparative metrics rank people, so the disclaimer is mandatory.
CAVEAT = ("association, not causation: assignment, PR difficulty and context are "
          "uncontrolled confounders — do not read as individual performance.")


@dataclass
class SeederFeederRow:
    person: str
    balance: float
    k: float
    tier: int = 3
    caveat: str = CAVEAT


@dataclass
class HeadToHeadPair:
    wins: int = 0
    losses: int = 0
    draws: int = 0
    mutes: int = 0
    n_shared: int = 0
    tier: int = 3
    caveat: str = CAVEAT


@dataclass
class ScrutinyRow:
    reviewer: str
    on_target_median: float | None
    baseline_median: float | None
    ratio: float | None
    tier: int = 3
    caveat: str = CAVEAT


@dataclass
class LongitudinalBucket:
    p90_h: float | None
    same_day_rate: float
    fast_rate: float
    tier: int = 1


# Boundary of a "same-day" iteration: resolved within one calendar day of arming.
_SAME_DAY_HOURS = 24.0
# "Fast" iteration: resolved within a working half-day.
_FAST_HOURS = 4.0


def author_share(pr_metrics) -> float | None:
    """Fraction of the service window the AUTHOR held (§6). `min(1, author_h/service_h)`.

    None when there is no service window (undefined, NOT zero) — a genuine-zero guard:
    "the author held 0% of nothing" is meaningless, so it must not read as 0.0.
    Capped at 1 so odd data (author_hours > service_hours) never exceeds a full share.
    """
    service = getattr(pr_metrics, "service_hours", None)
    author = getattr(pr_metrics, "author_hours", None)
    if service is None or author is None or service == 0:
        return None
    return min(1.0, author / service)


def seeder_feeder_balance(person_rows, k=None):
    """`reviewed − K·authored` per person → [SeederFeederRow] (§6, PR-count axis).

    K is the cohort mean reviewers/PR. `k=None` means DERIVE it from the data — it
    must never silently collapse to 0 (ignores authoring) or 1 (arbitrary 1:1). The
    LOC-based balance axis (§6) is deferred until the row schema exposes review LOC.
    """
    rows = list(person_rows)
    if k is None:
        k = _derive_k(rows)
    return [SeederFeederRow(person=r.person,
                            balance=float(r.reviewed_prs - k * r.authored_prs),
                            k=float(k))
            for r in rows]


def _derive_k(rows) -> float:
    """Cohort mean reviewers/PR: total review participations / total PRs authored.

    A data-derived K, never the forbidden 0/1 fallback. With no authored PRs the
    ratio is undefined; fall back to the mean reviewed count (still data-derived,
    still non-degenerate) rather than 0 or 1.
    """
    total_reviewed = sum(r.reviewed_prs for r in rows)
    total_authored = sum(r.authored_prs for r in rows)
    if total_authored:
        return total_reviewed / total_authored
    return (total_reviewed / len(rows)) if rows else 0.0


def head_to_head(reviewer_windows, epsilon_hours):
    """Pairwise reviewer comparison over PRs BOTH were armed on → {(a,b): HeadToHeadPair}.

    Shared PRs only (a PR only one of the pair touched is excluded from `n_shared`).
    On a shared PR: both respond and disarm within ε → draw; both respond, faster
    disarm wins; exactly one responds → that reviewer wins and the silent one is a
    `mute` (a mute PR is still a win for the responder). Pairs are keyed (a, b) with
    a < b; wins/losses are from `a`'s perspective. Tier 3, gated local-only.
    """
    # group windows by PR, then by reviewer within the PR
    by_pr: dict = {}
    for w in reviewer_windows:
        by_pr.setdefault(w.pr_id, {})[w.reviewer] = w

    pairs: dict = {}
    for _pr, per_reviewer in by_pr.items():
        reviewers = sorted(per_reviewer)
        for i in range(len(reviewers)):
            for j in range(i + 1, len(reviewers)):
                a, b = reviewers[i], reviewers[j]  # a < b (sorted)
                pair = pairs.setdefault((a, b), HeadToHeadPair())
                pair.n_shared += 1
                _score_pair(pair, per_reviewer[a], per_reviewer[b], epsilon_hours)
    return pairs


def _responded(window) -> bool:
    """A reviewer 'responded' on a PR iff the window carries a real disarm time."""
    return getattr(window, "hours", None) is not None


def _score_pair(pair, wa, wb, epsilon_hours):
    ra, rb = _responded(wa), _responded(wb)
    if ra and rb:
        if abs(wa.hours - wb.hours) <= epsilon_hours:
            pair.draws += 1
        elif wa.hours < wb.hours:
            pair.wins += 1          # a disarmed faster
        else:
            pair.losses += 1        # b disarmed faster
    elif ra and not rb:
        pair.wins += 1              # a responded, b stayed mute
        pair.mutes += 1
    elif rb and not ra:
        pair.losses += 1           # b responded, a stayed mute
        pair.mutes += 1
    # neither responded: no signal, not scored


def scrutiny_ratio(reviewer_windows, target_author) -> ScrutinyRow:
    """Leave-one-author-out: a reviewer's response on the target author's PRs vs the
    reviewer's baseline EXCLUDING the target (§6). `ratio = on_target / baseline`.

    The baseline excludes the target author so the comparison is "this author vs the
    rest", not "this author vs everyone including themselves". Tier 3, local-only.
    """
    windows = list(reviewer_windows)
    reviewer = windows[0].reviewer if windows else None
    on_target = [w.hours for w in windows if w.author == target_author]
    baseline = [w.hours for w in windows if w.author != target_author]

    on_median = stats.median(on_target)
    base_median = stats.median(baseline)
    ratio = (on_median / base_median) if (on_median is not None
                                          and base_median) else None
    return ScrutinyRow(reviewer=reviewer, on_target_median=on_median,
                       baseline_median=base_median, ratio=ratio)


def longitudinal_trend(pr_metrics_iter):
    """Month-bucketed iteration latency → {month: LongitudinalBucket} (§6). Tier 1.

    Buckets on the PR's `month` key (§6 longitudinal); within each bucket reports the
    p90 iteration latency, the same-day resolution rate and the fast (≤4h) rate.
    Tier 1 — a trend line, not a named ranking, so no association caveat needed.
    """
    buckets: dict = {}
    for prm in pr_metrics_iter:
        buckets.setdefault(prm.month, []).append(getattr(prm, "iteration_hours", None))

    out = {}
    for month, hours in buckets.items():
        clean = [h for h in hours if h is not None]
        n = len(clean)
        same_day = sum(1 for h in clean if h <= _SAME_DAY_HOURS)
        fast = sum(1 for h in clean if h <= _FAST_HOURS)
        out[month] = LongitudinalBucket(
            p90_h=stats.percentile(hours, 90),
            same_day_rate=(same_day / n) if n else 0.0,
            fast_rate=(fast / n) if n else 0.0)
    return out
