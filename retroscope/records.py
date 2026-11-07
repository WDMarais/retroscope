"""Forge-neutral record contract + computed-output DTOs (Pydantic v2).

Two families live here (ARCHITECTURE.md "Shared types"):

* the **input contract** (§1a–§1g) every backend `to_record` must produce, and
* the **computed-output DTOs** the metrics/aggregate layers return.

Timestamps are kept as **ISO-8601 strings**, verbatim — NOT parsed to datetime.
The record ingestion contract asserts `metadata.created_on == "<iso>"` against the
raw forge string, so coercion to `datetime` would break equality. `timeutil.parse`
converts to datetime only where arithmetic is needed.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Base(BaseModel):
    # ignore unknown keys so a forge/backend can carry extra raw fields without
    # breaking neutral validation; the neutral surface is exactly the typed fields.
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


# ── Forge-neutral input contract (§1a) ──────────────────────────────────────
class Person(_Base):
    id: str
    code: str | None = None
    name: str | None = None
    is_bot: bool = False


class ReviewerRef(_Base):
    person: Person
    origin: str = "round_robin"
    assigned_at: str | None = None
    selection: str = "auto"  # auto = round_robin∪roster; hand = author_picked∪escalated


class Comment(_Base):
    id: int
    author: Person
    content: str = ""
    created_on: str
    updated_on: str | None = None
    is_bot: bool = False
    is_inline: bool = False
    path: str | None = None
    parent_id: int | None = None
    resolution: dict | None = None
    pending: bool = False
    deleted: bool = False

    @property
    def is_live(self) -> bool:
        """§1e: one canonical live-comment predicate — not pending and not deleted."""
        return not self.pending and not self.deleted


class Actor(_Base):
    id: str
    is_bot: bool = False


class ActivityEvent(_Base):
    """§1b neutral vocabulary: push / force_push / approval / changes_requested /
    state_change."""
    type: str
    actor: Actor
    timestamp: str
    # push payload
    lines_added: int = 0
    lines_removed: int = 0
    is_merge_from_base: bool = False
    non_author_push_after_approval: bool = False
    commit_author: str | None = None  # push: who wrote it, when read off a commit (§1h)
    # state_change payload ('from'/'to' are reserved words → aliased)
    from_state: str | None = Field(default=None, alias="from")
    to_state: str | None = Field(default=None, alias="to")


class DiffstatFile(_Base):
    path: str
    lines_added: int = 0
    lines_removed: int = 0


class DiffstatTotals(_Base):
    lines_added: int = 0
    lines_removed: int = 0
    lines_changed: int = 0
    file_count: int = 0


class Diffstat(_Base):
    files: list[DiffstatFile] = Field(default_factory=list)
    totals: DiffstatTotals = Field(default_factory=DiffstatTotals)


class Metadata(_Base):
    id: str
    author: Person
    state: str
    created_on: str
    merged_on: str | None = None
    reviewers: list[ReviewerRef] = Field(default_factory=list)
    fetched_at: str | None = None
    ready_at: str | None = None       # backend-supplied draft-ready hook (§2c)
    description: str | None = None    # §10 / decision 3: PR body kept on the contract
    approval_after_merge: bool = False  # §1b GitHub data-quality flag
    repo: str | None = None           # "owner/name" — PR ids are only unique within it
    title: str | None = None          # §5a lens inputs, as at snapshot
    target_branch: str | None = None
    push_source: str | None = None    # §1h: "runs" | "commits" — where pushes were read


class ForgeRecord(_Base):
    metadata: Metadata
    comments: list[Comment] = Field(default_factory=list)
    activity: list[ActivityEvent] = Field(default_factory=list)
    diffstat: Diffstat = Field(default_factory=Diffstat)
    enrichment: dict = Field(default_factory=dict)
    # §12a: set (ISO instant) only on a record narrowed to events at or after it;
    # such a record never feeds per-PR metrics and is never cached as the PR's record.
    # Left out of the dump when unset, so a whole record serializes without the key.
    since: str | None = Field(default=None, exclude_if=lambda v: v is None)


# ── Computed-output contract (metrics layer) ────────────────────────────────
class LatencyBuckets(_Base):
    queue_hours: float | None = None
    queue_days: float | None = None
    active_review_hours: float | None = None
    active_review_days: float | None = None
    release_wait_hours: float | None = None
    release_wait_days: float | None = None
    service_hours: float | None = None
    service_days: float | None = None
    cycle_open_to_merge_hours: float | None = None
    cycle_open_to_merge_days: float | None = None
    time_to_approval_hours: float | None = None
    time_to_approval_days: float | None = None
    censored: bool = False
    # which duration stats are lower bounds (clock still running at snapshot) —
    # per stat, since an open PR's queue may have ended while its service has not
    censored_stats: list[str] = Field(default_factory=list)
    merged_below_required_approvals: bool = False
    redraft_count: int = 0
    unopened_draft: bool = False
    # business-days: present only when configured (§15); default None = "absent"
    queue_business_days: float | None = None
    active_review_business_days: float | None = None
    release_wait_business_days: float | None = None
    service_business_days: float | None = None


class ApprovalRound(_Base):
    round_index: int
    start: str | None = None          # round opened: PR ready (round 0) or the voiding push
    approved_at: str | None = None    # first approval landing in this round (None if unapproved)
    approvals: list = Field(default_factory=list)


class ApprovalRounds(_Base):
    rounds: list[ApprovalRound] = Field(default_factory=list)
    round_count: int = 0
    linecount_growth_pct: float | None = None
    approval_after_merge: bool = False


class ThreadSummary(_Base):
    thread_count: int = 0
    max_thread_depth: int = 0
    deep_thread: bool = False
    inter_turn_gaps_hours: list = Field(default_factory=list)
    mean_inter_turn_gap_hours: float | None = None
    p90_inter_turn_gap_hours: float | None = None
    re_engagement_count: int = 0
    author_context_comments: int = 0
    non_author_comments: int = 0


class ReviewerArm(_Base):
    """One arm of one reviewer on one PR (§3 walk). `kind` is the engaging event
    ("comment", "approval", "changes_requested"); both are None while still armed."""
    reviewer: str
    armed_at: str
    engaged_at: str | None = None
    kind: str | None = None


class AuthorArm(_Base):
    """One author arm (§4 walk). `kind` is the disarming event ("push" or "reply");
    both are None while still armed."""
    armed_at: str
    responded_at: str | None = None
    kind: str | None = None


class ResponseWindow(_Base):
    reviewer: str
    blocked_from: str | None = None
    hours: float | None = None
    resolved: bool = False
    close_reason: str = "censored"  # resolved|censored|superseded|declined|stalled
    stalled: bool = False
    cold: bool = False
    author_commits_in_window: int = 0


class AuthorWindow(_Base):
    blocked_from: str | None = None
    hours: float | None = None
    resolved: bool = False
    dormant: bool = False
    dormant_hours: float | None = None
    close_reason: str = "resolved"


class AuthorTimeline(_Base):
    available: bool = True
    timeline: list[AuthorWindow] = Field(default_factory=list)


class PRMetrics(_Base):
    id: str
    repo: str | None = None           # with id, the PR's identity across a pooled cohort
    author: str
    author_is_bot: bool = False
    state: str
    shape: str | None = None
    size_band: str | None = None
    lines_added: int = 0
    lines_removed: int = 0
    lines_changed: int = 0
    # latency (flattened from LatencyBuckets onto the per-PR row)
    queue_hours: float | None = None
    queue_days: float | None = None
    active_review_hours: float | None = None
    active_review_days: float | None = None
    release_wait_hours: float | None = None
    release_wait_days: float | None = None
    service_hours: float | None = None
    service_days: float | None = None
    cycle_open_to_merge_hours: float | None = None
    cycle_open_to_merge_days: float | None = None
    time_to_approval_hours: float | None = None
    time_to_approval_days: float | None = None
    censored: bool = False
    # which duration stats are lower bounds (clock still running at snapshot) —
    # per stat, since an open PR's queue may have ended while its service has not
    censored_stats: list[str] = Field(default_factory=list)
    queue_business_days: float | None = None
    active_review_business_days: float | None = None
    release_wait_business_days: float | None = None
    service_business_days: float | None = None
    # cadence-relative age (§2g): present only when a cadence is configured
    queue_windows: float | None = None
    active_review_windows: float | None = None
    release_wait_windows: float | None = None
    ttm_windows: float | None = None
    queue_severity: str | None = None
    active_review_severity: str | None = None
    release_wait_severity: str | None = None
    # engagement
    has_approval: bool = False
    approval_rounds: list[ApprovalRound] = Field(default_factory=list)
    round_count: int = 0
    thread: ThreadSummary | None = None
    non_author_comments: int = 0
    reviewer_windows: list[ResponseWindow] = Field(default_factory=list)
    author_timeline: AuthorTimeline | None = None
    author_hours: float | None = None
    dormant_hours: float | None = None
    month: str | None = None
    created_on: str | None = None     # YYYY-MM-DD, the §7b slice window's key
    iteration_hours: float | None = None
    manual_fields: list[str] = Field(default_factory=list)
    # §5a lens name → this PR's one label (analysis-time; the label, never the title)
    lenses: dict[str, str] = Field(default_factory=dict)
    # bot comment tally for this PR (bot id → live-comment count), rolled up into
    # AggregateMetrics.bot_engagement — bots are surfaced here, never armed as
    # reviewers (§2h / §3: a bot has no human reaction window).
    bot_comment_counts: dict = Field(default_factory=dict)
    # §1h who pushed / who closed (provisional readings, metrics.pushes)
    push_source: str | None = None
    maintainer_pushes: int = 0
    push_history_lost: bool = False
    rejected_by: str | None = None    # "person" | "bot" for a DECLINED PR


class Distribution(_Base):
    median: float | None = None
    p90: float | None = None
    mean: float | None = None
    n: int = 0
    tail_dominance_flag: bool = False


class SurvivalEstimate(_Base):
    """Kaplan–Meier quantiles over complete + censored (still-running) observations.

    Unlike Distribution, a still-open PR's lower bound is neither dropped nor
    mistaken for a finished wait. A quantile the curve never reaches (too many
    PRs still waiting at the longest follow-up) is None with *_reached=False —
    unknown, not zero and not a guess."""
    median: float | None = None
    p90: float | None = None
    median_reached: bool = False
    p90_reached: bool = False
    n: int = 0
    n_censored: int = 0
    method: str = "KAPLAN_MEIER"


class Correlation(_Base):
    """A named correlation carrying its METHOD + n, never a bare number (§7)."""
    value: float | None = None
    method: str = "SPEARMAN"
    n: int = 0


class ReviewerRollup(_Base):
    id: str
    is_bot: bool = False
    median_response_hours: float | None = None
    p90_response_hours: float | None = None
    unresolved_rate: float | None = None
    superseded_rate: float | None = None
    reviewed_loc_median: float | None = None
    reviewed_loc_p90: float | None = None
    reviewed_loc_mean: float | None = None
    reviewed_loc: int = 0
    prs_reviewed: int = 0


class AuthorRollup(_Base):
    id: str
    is_bot: bool = False
    median_response_hours: float | None = None
    p90_response_hours: float | None = None
    dormant_hours: float | None = None
    authored_count: int = 0
    state_counts: dict = Field(default_factory=dict)


class BotRollup(_Base):
    id: str
    is_bot: bool = True
    comment_count: int = 0
    prs_engaged: int = 0


class LensBucket(_Base):
    """§5a: the tier-1 block for one lens label — what `aggregate` reports for
    that subset alone. Deliberately no by_reviewer / by_author / relational rows."""
    summary: dict = Field(default_factory=dict)
    state_distribution: dict = Field(default_factory=dict)
    distributions: dict = Field(default_factory=dict)
    survival: dict[str, SurvivalEstimate] = Field(default_factory=dict)
    censored_fraction: dict = Field(default_factory=dict)
    warnings: list = Field(default_factory=list)


class AggregateMetrics(_Base):
    period: dict | None = None
    state_distribution: dict = Field(default_factory=dict)
    summary: dict = Field(default_factory=dict)
    distributions: dict = Field(default_factory=dict)
    by_reviewer: list[ReviewerRollup] = Field(default_factory=list)
    by_author: list[AuthorRollup] = Field(default_factory=list)
    bot_engagement: list[BotRollup] = Field(default_factory=list)
    shape_distribution: dict = Field(default_factory=dict)
    approval_coverage: float | None = None
    approval_miss_count: int = 0
    correlations: dict = Field(default_factory=dict)
    warnings: list = Field(default_factory=list)
    prs: list[PRMetrics] = Field(default_factory=list)
    # misinference-flag inputs (§16), filled by aggregate() and read by
    # flag_misinferences().
    bot_comment_fraction: float | None = None
    size_band_distribution: dict = Field(default_factory=dict)
    cadence_configured: bool = False
    censored_fraction: dict = Field(default_factory=dict)
    # §5 per duration stat: Kaplan–Meier estimate that keeps censored observations
    survival: dict[str, SurvivalEstimate] = Field(default_factory=dict)
    # §6 relational (second-order / comparative) metrics. The relational.py result
    # DTOs are module-local by design, so they are projected to plain JSON here:
    # author_share rolls per-PR shares into one Distribution; the named/comparative
    # rows (seeder_feeder / head_to_head / scrutiny) each carry a tier + an
    # "association, not causation" caveat; longitudinal is month-bucketed.
    author_share: Distribution | None = None
    seeder_feeder: list = Field(default_factory=list)
    head_to_head: list = Field(default_factory=list)
    scrutiny: list = Field(default_factory=list)
    longitudinal: dict = Field(default_factory=dict)
    # §5a lens name → label → LensBucket (a partition of `prs` per lens)
    by_lens: dict[str, dict[str, LensBucket]] = Field(default_factory=dict)

    def to_dict(self) -> dict:
        """§9: structured, JSON-serialisable data at the process boundary — nested
        DTOs (Distribution, Correlation, rollups) render to plain JSON types."""
        return self.model_dump(mode="json")


class CadenceDetection(_Base):
    type: str | None = None
    window_day: str | None = None     # weekday name of the detected cluster (§2g)
    window_duration_hours: float | None = None
    confidence: float | None = None
    pattern: str | None = None


class MisinferenceWarning(_Base):
    code: str
    stat: str | None = None
    message: str = ""
    check: list = Field(default_factory=list)
