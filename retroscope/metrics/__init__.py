"""retroscope.metrics — stateless per-PR computation over a ForgeRecord.

`compute_pr_metrics` composes the per-PR modules into one `PRMetrics` bundle — the
seam the tracer validates. `config` is coerced to a `Config` at the boundary; `now`
is the snapshot timestamp for censored observations (§1f), defaulting to the
record's `fetched_at`.
"""

from __future__ import annotations

from collections import Counter

from retroscope import stats
from retroscope.config import load_config
from retroscope.metrics import (approval_rounds, author, cadence, latency, lenses,
                                 pushes, reaction, shape, size, threads)
from retroscope.records import PRMetrics


def compute_pr_metrics(record, config, now=None) -> PRMetrics:
    if record.since is not None:    # §12a: a narrowed record lacks the PR's early events
        raise ValueError(f"PR {record.metadata.id}: per-PR metrics need the whole record, "
                         f"not one narrowed with since={record.since}")
    config = load_config(config)
    md = record.metadata
    totals = record.diffstat.totals

    buckets = latency.compute_buckets(record, config, now=now)
    windows = reaction.reviewer_windows(record, config, now=now)

    # §2i thread analysis: threads reconstructed from parent_id, human turns → gaps
    # (deferral signal), depth (churn signal, deep_thread past the default 4), reviewer
    # re-engagement, and the author's own root primers kept apart from engagement.
    # It is also the one definition of non_author_comments (live, non-bot,
    # non-author), so the row's top-level count is read from it, not recomputed.
    thread = threads.analyze(record, config)
    has_approval = any(
        e.type == "approval" and not e.actor.is_bot for e in record.activity)

    # bot comment tally (live comments only) → aggregate bot_engagement; bots are
    # counted here, never armed as reviewers.
    bot_comment_counts = dict(Counter(
        c.author.id for c in record.comments if c.is_live and c.is_bot))

    size_band = size.classify_band(totals.lines_changed, config.size_bands)
    m = PRMetrics(
        id=md.id,
        repo=md.repo,
        author=md.author.id,
        author_is_bot=md.author.is_bot,
        state=md.state,
        size_band=size_band,
        # §5a: labelled here, at analysis time — never stamped on the record
        lenses=lenses.apply(config, lenses.work_facts(record, size_band)),
        lines_added=totals.lines_added,
        lines_removed=totals.lines_removed,
        lines_changed=totals.lines_changed,
        has_approval=has_approval,
        non_author_comments=thread.non_author_comments,
        thread=thread,
        reviewer_windows=windows,
        month=(md.created_on or "")[:7] or None,
        created_on=(md.created_on or "")[:10] or None,
        bot_comment_counts=bot_comment_counts,
        push_source=md.push_source,
        maintainer_pushes=pushes.maintainer_pushes(record),
        push_history_lost=pushes.push_history_lost(record),
        rejected_by=pushes.rejected_by(record),
    )
    # flatten the latency buckets onto the per-PR row
    for field in (
        "queue_hours", "queue_days", "active_review_hours", "active_review_days",
        "release_wait_hours", "release_wait_days", "service_hours", "service_days",
        "cycle_open_to_merge_hours", "cycle_open_to_merge_days",
        "time_to_approval_hours", "time_to_approval_days", "censored", "censored_stats",
        "queue_business_days", "active_review_business_days",
        "release_wait_business_days", "service_business_days",
    ):
        setattr(m, field, getattr(buckets, field))

    # §2b approval rounds: round 0 opens at ready, a significant post-approval push
    # opens the next. Always computed (independent of cadence).
    rounds = approval_rounds.compute_rounds(record, config)
    m.approval_rounds = rounds.rounds
    m.round_count = rounds.round_count

    # §4 author-response mirror: the arm/disarm timeline pointed at the author.
    m.author_timeline = author.author_windows(record, config, now=now)
    _tl = m.author_timeline.timeline
    m.author_hours = (sum(w.hours for w in _tl if w.hours is not None)
                      if _tl else None)
    m.dormant_hours = (sum(w.dormant_hours or 0.0 for w in _tl)
                       if _tl else None)

    # §6 longitudinal iteration latency: the PR's representative REVIEWER response
    # time — the median of its resolved reviewer windows (the same arm→disarm
    # latency the same-day/fast/p90 trend buckets by month; spec §6 "reviewer
    # iteration latency by month"). None when no reviewer resolved, so a PR with no
    # completed response drops out of the trend rather than reading as zero. Stat
    # math goes through stats.py (decision 1), never inline.
    m.iteration_hours = stats.median(
        [w.hours for w in windows
         if w.close_reason == "resolved" and w.hours is not None])

    # cadence-relative age (§2g): emitted only when a cadence is configured; the raw
    # *_days above are always present regardless.
    if config.cadence:
        m.queue_windows = cadence.windows_elapsed(m.queue_hours, config.cadence)
        m.active_review_windows = cadence.windows_elapsed(
            m.active_review_hours, config.cadence)
        m.release_wait_windows = cadence.windows_elapsed(
            m.release_wait_hours, config.cadence)
        m.ttm_windows = cadence.windows_elapsed(
            m.cycle_open_to_merge_hours, config.cadence)

        # §2g severity: map each stage's window count to a severity label. Thresholds
        # come from the cadence dict (default ascending triple → missed/hanging/
        # catastrophic). Gated on cadence — without windows there is nothing to grade,
        # so the *_severity fields stay None (test_no_cadence_configured_omits_*).
        thr = (config.cadence.get("severity_thresholds", [1, 2, 4])
               if isinstance(config.cadence, dict) else [1, 2, 4])
        m.queue_severity = cadence.severity(m.queue_windows, thr)
        m.active_review_severity = cadence.severity(m.active_review_windows, thr)
        m.release_wait_severity = cadence.severity(m.release_wait_windows, thr)

    # §2e shape: one class per PR over the now-populated signals (comments, cadence
    # windows, approval, diffstat composition). Read straight off `m` — the PRMetrics
    # row IS the "metrics-subset" bundle shape.classify was designed to consume. The
    # churn/deferral branches need active_review_windows, so this runs after cadence.
    m.shape = shape.classify(record, config, metrics=m)
    return m
