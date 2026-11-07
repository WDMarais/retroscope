# Architecture — retroscope

> Handoff artifact from `architecture-proposer` to `implementation-writer`.
> Ratifies (or revises) the harness-writer skeleton against the red suite (`tests/spec/`,
> 190 strict-xfail tests) and the spec (`spec.md`, §1–§16).

## Signed-off decisions (this session)

1. **Stats engine: Python-first, DuckDB-shaped seams.** numpy + `scipy.stats.spearmanr`
   behind a single `stats.py` surface; `aggregate` consumes a materialized iterable of flat
   per-PR / per-pair rows and never pre-collapses. DuckDB is a *scaling path* (added when a
   real cache outgrows memory), and because those two seams already exist, the later port is a
   localized swap of `stats.py` internals + the group-by at the aggregation boundary — not a
   rearchitecting. The memory bound itself (JSONL streaming, one-PR-at-a-time compute) is
   independent of DuckDB and is adopted now.
2. **by_reviewer rate denominator: total-minus-stalled.** `unresolved_rate` and
   `superseded_rate` divide by the reviewer's *live* windows (resolved + censored + superseded).
   Consistent with excluding stalled dead time from the response median.
3. **`Metadata.description` added to the record contract.** Both backends populate it
   (GitHub `body` / Bitbucket `description`); §10 strip and agent-consumption keep it.
4. **Cadence (§2g) deferred, simple algorithm.** Implement last: modal merge-weekday;
   `confidence = fraction of merges in the modal window`. Satisfies the >0.5 / <0.3 threshold
   assertions without over-committing. Sprint/quarterly/N-batch detection named, not built.

Two skeleton revisions ratified: **hoist `is_significant_push` → `metrics/churn.py`** (a leaf
both `latency`, `approval_rounds`, and `reaction` import, instead of `reaction`/`latency`
depending on `approval_rounds`); **consolidate all output DTOs into `records.py`** (the
harness's `_NS`/`sig`/`_prm`/`_w` doubles across 5 files prove they are the shared contract,
not module-local).

---

## Module layout

```
retroscope/
  __init__.py
  records.py            # Pydantic: ForgeRecord contract + ALL computed-output DTOs
  config.py             # Pydantic Config model + documented defaults
  timeutil.py           # domain-free time/interval/weekend/business-day math      (LEAF)
  stats.py              # domain-free percentile/median/distribution/spearman      (LEAF ← DuckDB seam)
  identity.py           # is_bot / resolve_person / anonymise                       (← config)
  tiers.py              # TIER_1 / TIER_3 / project: output-granularity gate (§14b) (LEAF)
  aggregate.py          # aggregate / distribution / flag_misinferences            (← stats, records)
  overrides.py          # apply / apply_batch                                       (← records)
  strip.py              # strip_record                                             (← records)
  fetch.py              # get(...)                       Transport protocol         (I/O terminal)
  batch.py              # run / retry_failed             Fetcher + Store protocols  (I/O terminal)
  discovery.py          # find / in_cohort               Scanner protocol           (I/O terminal)
  backends/
    __init__.py
    github.py           # to_record(raw, *, config, fetched_at)
    bitbucket.py        # to_record(raw, *, config, fetched_at)
  metrics/
    __init__.py         # compute_pr_metrics(record, config, now=None)  ORCHESTRATOR
    churn.py            # is_significant_push                                        (LEAF, hoisted)
    size.py             # classify_band                                             (LEAF)
    latency.py          # compute_buckets              (← timeutil, churn)
    approval_rounds.py  # compute_rounds               (← churn)
    threads.py          # analyze
    author.py           # author_windows              (← timeutil)
    reaction.py         # reviewer_windows / blocking_available  (← churn, timeutil)
    shape.py            # classify / stage_flags       (consumes a PRMetrics-subset bundle)
    cadence.py          # detect / windows_elapsed / severity   (deferred, last)
    relational.py       # author_share / seeder_feeder_balance / head_to_head /
                        #   scrutiny_ratio / longitudinal_trend
  display/              # terminal rendering only; imported by NOTHING in metrics/strip (not under test)
```

---

## Shared types (all in `records.py`)

Pydantic v2 models. The neutral core is always present; forge specifics live in optional
`enrichment`. "illegal states unrepresentable" matters most on the record — validate at
ingestion, never deep in metrics.

### Input contract (§1a–§1g)
- **`Person`** `{ id: str, code: str|None, name: str|None, is_bot: bool }` — one canonical
  identity (§1d); `is_bot` baked at ingestion (§1c), never re-derived downstream.
- **`ReviewerRef`** `{ person: Person, origin: str, assigned_at: datetime, selection: "auto"|"hand" }`
  — §1g provenance; `selection` precomputed from `origin` (auto = round_robin∪roster; hand =
  author_picked∪escalated).
- **`Comment`** `{ id, author: Person, content: str, created_on, updated_on, is_bot, is_inline,
  path: str|None, parent_id: int|None, resolution: {resolved_at}|None, pending: bool, deleted: bool }`
  — live iff `not pending and not deleted` (§1e); `is_live` is a computed property.
- **`ActivityEvent`** `{ type, actor: {id, is_bot}, timestamp, **typed payload }` — vocab (§1b):
  `push{lines_added,lines_removed,is_merge_from_base}`, `approval`, `changes_requested`,
  `state_change{from,to}`. Model as a tagged union or a single model with optional payload
  fields — implementer's call; the suite only reads attributes.
- **`DiffstatFile`** `{ path, lines_added, lines_removed }`; **`Diffstat`**
  `{ files: [DiffstatFile], totals: {lines_added, lines_removed, lines_changed, file_count} }`.
- **`Metadata`** `{ id, author: Person, state, created_on, merged_on: datetime|None,
  reviewers: [ReviewerRef], fetched_at: datetime, ready_at: datetime|None,`
  **`description: str|None }`** ← NEW (decision 3).
- **`ForgeRecord`** `{ metadata: Metadata, comments: [Comment], activity: [ActivityEvent],
  diffstat: Diffstat, enrichment: dict }`.

### Computed-output contract (metrics layer)
- **`LatencyBuckets`** — `queue_hours/days`, `active_review_hours/days`, `release_wait_hours/days`,
  derived `service_hours/days`, `cycle_hours/days`, `time_to_approval_hours/days`, and optional
  `*_business_days` (only when business-days configured, §15) and `*_windows`/`*_severity` (only
  when cadence configured, §2g). Missing endpoint → `None`, never `0.0` (genuine-zero guard).
- **`ApprovalRound`** `{ round_index, opened_by_push_at, approvals: [...], linecount_growth_pct }`;
  `compute_rounds` returns `(rounds, round_count)`.
- **`ThreadSummary`** `{ thread_count, max_thread_depth, inter_turn_gaps, re_engagement_count,
  author_context_comments, non_author_comments }`.
- **`ResponseWindow`** (§3) `{ reviewer, blocked_from, hours, resolved: bool, close_reason:
  "resolved"|"censored"|"superseded"|"declined"|"stalled", stalled: bool, cold: bool,
  author_commits_in_window: int }`.
- **`AuthorTimeline`** (§4) `{ available: bool, timeline: [ {blocked_from, hours, resolved,
  dormant, dormant_hours, close_reason} ] }`.
- **`PRMetrics`** — the per-PR bundle (see explicit field list under `metrics.__init__` below;
  this is the seam the tracer validates).
- **`Distribution`** `{ median: float|None, p90: float|None, mean: float|None, n: int,
  tail_dominance_flag: bool }` — n=0 → all stats `None` (never 0.0). `tail_dominance_flag`
  iff `mean > 2*median`.
- **`AggregateMetrics`** `{ period, state_distribution: {state:count}, summary,
  distributions: {field: Distribution}, by_reviewer: [ReviewerRollup],
  by_author: [AuthorRollup], bot_engagement: [BotRollup], shape_distribution: {shape:count},
  approval_coverage: float, approval_miss_count: int, correlations: {name: {value, method, n}},
  warnings: [MisinferenceWarning], prs: [PRMetrics] }`.
- **`CadenceDetection`** `{ type, window_day, window_duration_hours, confidence }` OR
  `{ pattern: "none_detected", confidence }`.
- **`MisinferenceWarning`** `{ code, stat, message, check: [field] }`.

### Rollup sub-types (in `records.py`, consumed by aggregate + display)
- **`ReviewerRollup`** `{ id, is_bot, median_response_hours, p90_response_hours,
  unresolved_rate, superseded_rate, reviewed_loc_median/p90/mean/sum, prs_reviewed, ... }`.
  `unresolved_rate` and `superseded_rate` divide by **live windows (total − stalled)** (decision 2).
- **`AuthorRollup`**, **`BotRollup`** — analogous.

### Relational DTOs — LOCAL to `metrics/relational.py`
Produced and consumed only within relational + display, so they stay module-local (not in the
shared contract): `AuthorShareRow`, `SeederFeederRow {person, balance, k, tier, caveat}`,
`HeadToHeadPair {wins, losses, draws, mutes, n_shared, tier}`, `ScrutinyRow {reviewer,
on_target_median, baseline_median, ratio, tier, caveat}`, `LongitudinalBucket {same_day_rate,
fast_rate, p90_h, tier}`. Every one carries a `tier` and (where comparative) an
`"association, not causation"` `caveat` — the tone-governance contract is behaviour, not decoration.

---

## Implementation order (DAG)

1. **`records.py`** — the contract; highest fanout, everything imports it. Build with `config.py`.
2. **`config.py`** — validated `Config` model + defaults (size bands, severity thresholds, bot
   patterns, weekend window, cadence, epsilon). Load-time validation.
3. **Leaves** (parallelizable): **`timeutil.py`**, **`stats.py`**, **`metrics/churn.py`**,
   **`metrics/size.py`** — domain-free, no retroscope deps beyond stdlib/numpy/scipy.
4. **`identity.py`** — `is_bot` / `resolve_person` / `anonymise` (← config).
5. **`backends/github.py`** + **`backends/bitbucket.py`** — `to_record`; the §1 GitHub∩Bitbucket
   contract. **← TRACER STARTS HERE.**
6. **`metrics/{latency, approval_rounds, threads, author, reaction}.py`** — per-PR sequential
   walks (← records, timeutil, churn). Pure Python, bounded memory per PR.
7. **`metrics/shape.py`** (consumes PRMetrics-subset bundle), then **`metrics/cadence.py`** (last).
8. **`metrics/__init__.compute_pr_metrics`** — orchestrator composing 5–7 into `PRMetrics`.
9. **`aggregate.py`** — PRMetrics iterable → `AggregateMetrics` (the DuckDB-swap boundary;
   all stats via `stats.py`).
10. **`metrics/relational.py`** — consumes retained per-PR / per-pair rows.
11. **`overrides.py`**, **`strip.py`** — consume PRMetrics / ForgeRecord.
12. **`fetch.py`**, **`batch.py`**, **`discovery.py`** — I/O terminals; inject
    Transport / Fetcher+Store / Scanner protocols so they stay pure and testable.
13. **`display/`** — terminal rendering, last (not under test).

---

## Per-module interface

### `records.py`, `config.py`
Types above. `config.default_config() -> Config`; `Config` validated at load (tech-rec #6).
Harness passes config as a plain dict — accept a dict and validate internally, OR accept a
`Config`; ratify a single `Config.model_validate(dict)` entrypoint at the boundary and pass
`Config` inward. `DEFAULT_SIZE_BANDS` lives here (mirrored in `_builders.py`).

### `stats.py`  (LEAF — the DuckDB seam)
- `percentile(values, q) -> float|None` — `numpy.percentile`, linear interpolation (trivial-gap resolution).
- `median(values) -> float|None`
- `distribution(values) -> Distribution` — `{median, p90, mean, n, tail_dominance_flag}`;
  `n=0 → None` stats. Implied by `test_aggregation::test_distribution_*`.
- `spearman(xs, ys) -> {value, method: "SPEARMAN", n}` — `scipy.stats.spearmanr`.
  Implied by `test_output_display::test_correlation_carries_method_and_n`.
- **Rule: no inline stat math anywhere else in the codebase.** This is the swap surface.

### `timeutil.py`  (LEAF)
ISO-8601 parse (Z-suffix), interval subtraction, `resolve_weekend_window((start,end)) -> window`,
weekend/business-day overlap, and `_merged_overlap(draft ∪ weekend)` union-before-subtract so a
weekend inside a draft window is never double-subtracted. Implied by `test_weekend_exclusion`,
`test_draft_exclusion`.

### `metrics/churn.py`  (LEAF, hoisted)
- `is_significant_push(cumulative_lines, pr_total_lines) -> bool` — `cumulative_lines >
  min(0.05 * pr_total_lines, 50)`. The one discriminator shared by §2a stale-on-push, §2b rounds,
  §3 re-arm. Implied by `test_approval_rounds`, `test_reviewer_reaction::test_*_burst_*`.

### `metrics/size.py`  (LEAF)
- `classify_band(lines_changed, bands=DEFAULT) -> str` — ordered `(name, max)`; final band
  `max=None`. Fully pinned (§2f); no gaps.

### `identity.py`
- `is_bot(account, config) -> bool` — layered: force_human (wins all) → force_bot → forge type
  `Bot` → name pattern (substring list, case-insensitive) → default False. `test_bot_identification`.
- `resolve_person(*spellings) -> Person` — collapse spellings to one identity (§1d).
- `anonymise(rows, config, *, tier=1, run_salt=None) -> rows` — read-time projection to opaque
  codes; **R-namespace humans / B-namespace bots**; stable within a run, reassignable across runs
  (`run_salt` honoured). `test_anonymisation`, `test_output_display`.

### `tiers.py`
- `TIER_1`, `TIER_3` — every `AggregateMetrics` field in exactly one (tested against
  `model_fields`, so a new field must be classified).
- `project(payload, tier) -> dict` — keeps the tier's blocks of a dumped aggregate; the
  rest are absent. Tier 2 and unknown tiers raise `ValueError`. Applied in `run.main`
  after `identity.code_output`, at the same boundary. `test_tier_gating`.

### `backends/github.py`, `backends/bitbucket.py`   ← TRACER
- `to_record(raw, *, config=None, fetched_at=None) -> ForgeRecord`. Config injected so `is_bot`
  bakes once; `fetched_at` stamped here (§1f). Forge specifics (GitHub `diff_position`/`commit_id`,
  Bitbucket `from_line`/`to_line`, tasks) land in `enrichment`, never the neutral shape.
  `test_record_ingestion` (esp. `test_cross_forge_equivalence`), `test_get_fetch` anchoring.

### `metrics/latency.py`
- `compute_buckets(record, config, now=None) -> LatencyBuckets`. K = `config.required_approvals`
  (default 1). Subtract draft (§2c) always, weekend (§2d) when configured, via `timeutil`.
  Stale-on-push voids a standing approval via `churn.is_significant_push`. Open PR → censored at
  `now`/`fetched_at`; still-draft → `queue_hours=None`. `test_latency_buckets`, `test_draft_exclusion`,
  `test_weekend_exclusion`, `test_time_units`.

### `metrics/approval_rounds.py`
- `compute_rounds(record, config) -> (rounds, round_count)`. A significant post-approval push voids
  standing approvals toward K and opens a round. Base-branch merges excluded. `test_approval_rounds`.

### `metrics/threads.py`
- `analyze(record, config) -> ThreadSummary`. Reconstruct from `parent_id`; turns sorted by
  timestamp; bots and author-context roots excluded from reviewer engagement. `test_thread_analysis`.

### `metrics/author.py`
- `author_windows(record, config, now=None) -> AuthorTimeline`. Reviewer comment/changes_requested
  arms (bare approval does not); author push/reply disarms. One timeline. Dormant retained + flagged;
  draft charged; weekends excluded. `test_author_response`.

### `metrics/reaction.py`
- `reviewer_windows(record, config, now=None) -> [ResponseWindow]` (always a list).
- `blocking_available(record) -> bool` — False when no commit timeline. **Ratified split**:
  predicate + always-a-list, not a union/wrapper (aligns with §8 "no union types"). Commit arms a
  disengaged reviewer; comment/approval disarms; significant push (`churn`) re-arms; live bursts
  coalesce to one window. Close taxonomy routes hours. `test_reviewer_reaction`.

### `metrics/shape.py`
- `classify(record, config, metrics=None) -> str` (one of 10 shapes).
- `stage_flags(record, config, metrics=None) -> {queue_flag, active_review_flag, release_wait_flag}`.
  `metrics` is a **PRMetrics-subset bundle** (`non_author_comments`, `active_review_windows`,
  `ttm_windows`, `queue_days`, `has_approval`, + diffstat for composition) — see seam note.
  `test_shape_classification`.

### `metrics/cadence.py`  (deferred, last)
- `detect(records) -> CadenceDetection` — modal merge-weekday; `confidence = modal-window fraction`.
- `windows_elapsed(hours, cadence) -> float`; `severity(windows, thresholds) -> label|None`
  (default `[1,2,4]` → missed/hanging/catastrophic). `test_cadence`.

### `metrics/__init__.py`  (orchestrator — the seam the tracer validates)
- `compute_pr_metrics(record, config, now=None) -> PRMetrics`. **PRMetrics explicit fields**
  (closing the seam gap the harness left as `_NS`/`sig` doubles):
  `id, author, state, shape, size_band, lines_changed`;
  latency `queue_hours/days, active_review_hours/days, release_wait_hours/days, service_hours/days,
  cycle_hours/days, time_to_approval_hours/days` (+ optional `*_business_days`, `*_windows`,
  `*_severity`); `has_approval, approval_rounds: [ApprovalRound], round_count`;
  `thread: ThreadSummary, non_author_comments`; `reviewer_windows: [ResponseWindow]`;
  `author_timeline: AuthorTimeline, author_hours, dormant_hours`;
  `month` (bucket key for §6 longitudinal), `iteration_hours`;
  `manual_fields: []` (§8). Anonymisation + tier projection applied *after* compute, at output.

### `aggregate.py`  (DuckDB-swap boundary)
- `aggregate(pr_metrics_iter, config) -> AggregateMetrics`. Consumes a **materialized iterable of
  flat rows**; retains per-PR / per-pair rows (§6). Rollups: distributions (via `stats`),
  by_reviewer/by_author (bots separated into `bot_engagement`, never ranked), shape/state tallies,
  approval coverage, correlations. **Rate denominator = total − stalled** (decision 2).
- `distribution(values) -> Distribution` — delegates to `stats.distribution`.
- `flag_misinferences(aggregate, rules=None) -> [MisinferenceWarning]` — 7 defaults (TAIL_HEAVY,
  LOW_N, HIGH_CENSORED, LOW_APPROVAL_COVERAGE, BOT_DOMINATES, SIZE_BAND_COLLAPSE, NO_CADENCE) +
  user rules `{code, condition, message, check}`. `test_aggregation`, `test_misinference`.

### `metrics/relational.py`
- `author_share(pr_metrics) -> float|None` (`min(1, author_h/service_h)`; None if no service window).
- `seeder_feeder_balance(person_rows, k=None) -> [SeederFeederRow]` (`reviewed − K·authored`;
  k=None → derive cohort mean reviewers/PR, never 0/1 fallback).
- `head_to_head(reviewer_windows, epsilon_hours) -> {(a,b): HeadToHeadPair}` (shared PRs only).
- `scrutiny_ratio(reviewer_windows, target_author) -> ScrutinyRow` (leave-one-author-out).
- `longitudinal_trend(pr_metrics_iter) -> {month: LongitudinalBucket}`. `test_relational`.

### `overrides.py`
- `apply(pr_metrics, override_fields) -> pr_metrics` — set fields (no validation), recompute
  derived fields, list touched + derived in `manual_fields`. Plain scalars, no union types.
- `apply_batch(pr_metrics_iter, pr_ids, override_fields)`. `test_manual_overrides`.
  **Requires a declared override→derived-field derivation map** (see pre-impl decisions).

### `strip.py`
- `strip_record(record, profile="blind_review", strip_authors=False) -> dict`. Presets +
  `{keep:[...]}` custom. Authors kept by default; bots excluded in **every** profile. Keeps
  `metadata.description`. `test_strip`.

### `fetch.py`, `batch.py`, `discovery.py`  (I/O terminals — injected protocols)
- `fetch.get(repo, pr_id, config, transport, require=None) -> {record, fetch_errors,
  required_missing}`. Metadata-success → exit-zero + `fetch_errors`; not-found → raise. `Transport`
  protocol: `.fetch(resource)`, exception = failure. `test_get_fetch`.
- `batch.run(pr_refs, config, fetcher, store, force_refresh=False) -> {completed, failed, records}`;
  `batch.retry_failed(prior_result, config, fetcher, store)`. `Fetcher`: `fetch(ref, config)`;
  `Store`: `has/get/save`. Per-PR partial failure; idempotent skip. `test_batch`.
- `discovery.find(slug, config, strategy="branch_convention") -> [{repo, pr_id}]`;
  `discovery.in_cohort(record, window) -> bool` (created_on gate, §1f). `Scanner` protocol injected.
  `test_find`, `test_record_ingestion` cohort cases.

---

## Deferred test concerns (visible for implementation-writer)

- **`test_find::test_find_returns_repo_pr_pairs`** expects fixed `(foo,12)/(bar,34)` pairs but
  `discovery.find` takes no scanner — needs an injected `Scanner` double at implementation time.
  The test will need a fixture seam added (flagged, not yet changed).
- **Relational / overrides / misinference input doubles** (`_prm`/`_person`/`_w`/`_NS`) stand in
  for real DTOs. Once `records.py` + `PRMetrics` land, these tests should bind to real objects;
  until then they assert against the double's attributes. No change needed to pass, but the seam
  is the DTO contract above.
- **`test_time_units` business-days** asserts presence/absence only, not the 13→9 value — the
  business-day calendar rule is unpinned (see pre-impl).

---

## Pre-implementation decisions required

1. **Override → derived-field derivation map (§8).** `overrides.apply` must know that overriding
   `first_engagement_at` recomputes `active_review_days` (and which other edges exist). This is a
   small declared dependency graph, not inferrable from the tests. **Blocks `overrides.py` only.**
   Recommend: a static `DERIVED_FROM = {source_field: [derived_fields]}` map in `overrides.py`,
   seeded with the one edge the suite asserts, extended as compute grows.
2. **Business-day calendar rule (§15).** The 13→9 example needs a concrete weekday/holiday rule +
   tz handling. **Blocks the business-days branch of `latency` only** (presence/absence passes
   without it). Recommend deferring the *value* case; emit the field when configured, refine the rule
   when a real cohort needs it.
3. **`find` unknown-strategy behaviour (§13).** Reject vs ignore vs NotImplementedError is unpinned
   *and untestable against the skeleton* (indistinguishable from its own NotImplementedError). Pin
   in spec before writing that case. **Blocks nothing** (no test asserts it).

None of these block the tracer or the core latency/reaction/aggregate path.

---

## Tracer bullet (recommended, signed off)

One vertical slice before horizontal fan-out, to validate the `ForgeRecord → PRMetrics →
AggregateMetrics` seam with real field names before 190 tests' worth of breadth assumes it:

> **Slice:** a single real GitHub `healthy_review` PR through
> `github.to_record → compute_pr_metrics → aggregate → one by_reviewer row`.
> Un-xfail only the ~4 tests on that path (`test_record_ingestion` GitHub happy-path,
> `test_latency_buckets::test_basic_healthy_review`, `test_reviewer_reaction::test_basic_resolved_window`,
> `test_aggregation::test_by_reviewer_keeps_response_median_apart_…`). Prove the three DTOs agree,
> then fan out layer by layer.

**Instruction to implementation-writer:** AI agents pull hard toward horizontal layering —
finishing all of `metrics/` before touching `aggregate`, then discovering the DTO seam is wrong
deep in a long context, where rework is most expensive. **Actively resist this.** Build the tracer
first; only after the seam holds, implement in DAG order. The per-layer contracts are all tested,
so once the tracer confirms the seam, horizontal fan-out is safe.

---

# Residual-red addendum (2026-09-05)

Scoped pass over the **51 xfail remaining** after the tracer + 6 implementation-writer
passes landed 139 green. Everything above is settled ground truth; this section only
adds contracts for the residual-red modules: `resolve_person`/`bitbucket`, `relational`,
`misinference`, `overrides`, plus rulings on `get_fetch` enrichment and `find`. No tracer
needed — the `ForgeRecord→PRMetrics→AggregateMetrics` seam is already proven; these are
leaves and I/O terminals hanging off it.

## R1 — canonical person identity (§1d) — SIGNED OFF

`person.id` is the **stable account key**: GitHub `login`, Bitbucket `account_id`. This is
the only rule §1d supports — display_name is the varying spelling, so it cannot be the key.
`resolve_person` collapses spellings by keying id on the account key; `name` carries a
display spelling (author's/first-seen). `is_bot` via `identity.is_bot`, baked once.

**Harness reconciliation (approved):** `test_record_ingestion.raw_bitbucket` default author
`account_id` `"u-jdoe"` → `"j.doe"`, so the same human carries the same canonical token in
both forge representations (a prerequisite of cross-forge equivalence, not a code concern).
Verified safe against the other 9 record_ingestion tests (they override the author or assert
only on comments).

- `identity.resolve_person(*accounts) -> Person` — id = account key, name = a display spelling.
- `backends.bitbucket.to_record(raw, *, config=None, fetched_at=None) -> ForgeRecord` — reads
  the real API shapes (§1i): the PR object plus `activity`/`comments`/`diffstat`/`commits`
  lists. `changes.status` → terminal state_change (actor = closer), `changes.draft` → DRAFT↔OPEN,
  head changes between `update` rows → pushes (`push_source: updates`), previous head gone from
  `commits` → force_push (approximate), `changes.reviewers` → provenance (author adds within 60s
  of open = roster), `approval`/`changes_requested` → events, `inline.{from,to}` → enrichment.

## R2 — residual input shapes (no test change; duck-typed)

- **`metrics/relational.py`** — `author_share(prm)`, `longitudinal_trend(prms)` read PRMetrics
  fields; `seeder_feeder_balance(rows, k)`, `head_to_head(windows, epsilon_hours)`,
  `scrutiny_ratio(windows, target_author)` read projected rows (`.reviewed_prs/.authored_prs`)
  and widened windows (`ResponseWindow` + `.pr_id` + `.author`). Result DTOs local to the module
  (fields: seeder→`person/balance/k/tier/caveat`; h2h pair→`wins/losses/draws/mutes/n_shared/tier`;
  scrutiny→`reviewer/on_target_median/baseline_median/ratio/tier/caveat`; longitudinal[month]→
  `p90_h/same_day_rate/tier`). Every named/comparative result carries `tier` + an "association,
  not causation" `caveat`. **k=None means derive-from-data, never 0/1:1.**
- **`aggregate.flag_misinferences(aggregate, rules=None)`** — reads via `getattr` (works on the
  DTO and on test doubles). Thresholds: TAIL_HEAVY (mean>2·median or tail_dominance_flag), LOW_N
  (n<10), HIGH_CENSORED (censored_fraction[stat]>0.30), LOW_APPROVAL_COVERAGE (<0.70), BOT_DOMINATES
  (bot_comment_fraction>0.50), SIZE_BAND_COLLAPSE (one non-empty band), NO_CADENCE (a release_wait
  distribution present while cadence_configured is False). User rules: `{code, condition(agg)->bool,
  message, check}`. Warning shape `{code, stat, message, check:[field...]}`.
- **`overrides.apply(prm, fields) -> prm`** / **`apply_batch(rows, pr_ids, override_fields) -> rows`**
  — set attributes on the PRMetrics object (plain scalars, no wrapper, no validation), append every
  touched field + its derived fields to `manual_fields`. Derived-field flag map (only edge tested):
  `{"first_engagement_at": ["active_review_days"]}`.

## R3 — test reconciliations — SIGNED OFF

- `test_get_fetch` enrichment trio → rewrite to the object contract (`rec.comments[i].path`,
  `rec.enrichment["<forge>"]["comments"]`). Stale dict-shape, born f3bb891 before the object
  contract (af76ec8 / 1485c21).
- `test_find` → `discovery.find(slug, config, strategy=..., *, scanner)` with an injected fake
  scanner in the 2 tests (same seam pattern as `batch`/`fetch`).

## Residual DAG
1. `identity.resolve_person` — high-fanout, blocks bitbucket.
2. `backends/bitbucket.to_record` — unblocks `test_record_ingestion` (10).
3. `get_fetch` enrichment (test rewrite; both backends' enrichment blocks now exist).
4. `metrics/relational` — independent (new local result DTOs).
5. `aggregate.flag_misinferences` (+ 4 new `AggregateMetrics` fields, defaulted).
6. `overrides.apply` / `apply_batch` — independent.
7. `discovery.find` (+ scanner protocol; test rewrite) — I/O terminal, last.

## Deferred (untested here — do NOT implement blind)
- `overrides` actual recompute of derived fields (only flagging is tested).
- `relational` LOC-based seeder/feeder axis (only the PR-count axis is asserted).

---

# Review-bunching addendum (2026-11-07)

Scope: the red suite for spec §12a `since` and §17 review bunching (163 strict xfails in
`tests/spec/test_since.py` and `tests/spec/test_bunching_{config,series,effort,wait,bots,cli}.py`,
fixtures in `tests/spec/_bunching.py`). Everything above stays ground truth; this section
adds the contracts for the new block, the walk extractions it needs and the run wiring.

## B1 - signed-off decisions

- **Pre-window PRs: fetch whole, walk whole.** Every pre-window PR is fetched whole through
  the normal cached `_gather` path. Arm/engage walks run over its full history; only events
  inside the window are counted. `since.narrow`, the RawStore refusal, the
  `compute_pr_metrics` refusal and `ForgeRecord.since` are still built (§12a contract). A
  narrowed record handed to bunching treats every armable reviewer (assigned, or
  engaging at any point, as `reaction._armable`) as armed at `since`.
- **Discovery: search plus cache scan.** GitHub `repo:o/r is:pr created:<FROM updated:>=FROM`;
  Bitbucket `created_on < FROM AND updated_on >= FROM`. Overshoot is harmless (out-of-window
  events are ignored); the 1000-result cap raises the existing "narrow the window" ForgeError.
  Offline `analyse` scans the repo's cached envelopes created before FROM.
- **merge_rate is closed-only:** merged / (merged + declined); null with no closed PRs.
- **long_open:** each section's `approval_merge` gains
  `long_open: {older_than_days: N, n, prs: [...]}`: cohort PRs still open at the snapshot whose
  age from `created_on` exceeds N days, drafts included. `bunching.long_open_days`, default 30.
  Report content, not a warning.
- **rework_after_gap is always an int** (0 or n). The null-on-no-reviewer-activity rule covers
  only the reviewer-derived effort fields.
- **Bot PRs (gap 3):** a bot author's significant push re-arms reviewers (as §3, via
  `is_author_push`) but is never follow-through or rework.
- **17k wait (gap 6)** is literally `latency.compute_buckets().queue_hours` of the cohort PR:
  draft time always subtracted, weekends subtracted when `exclude_weekends` is on.
- **Pre-window 404:** the usual skip line, `pre_window_skipped += 1`, no `fetch_errors` entry.
- **`bunching/` is a package**; `pre_window_skipped` and `forge` are kwargs of
  `compute_bunching` (records do not carry their forge; the flag is per block).

## B2 - conventions (implementation-trivial batch, signed off)

- Config: `release_day` and `timezone` top level; `release_day` normalised to a 3-letter key
  ("thu"), `timezone` reported as the IANA name given or "UTC+HH:MM". Thresholds under
  `bunching`: `length_bands {sparse_below: 50, verbose_above: 5000}`, `follow_through_days: 14`,
  `seen_within_days: [1, 3]`, `long_open_days: 30`. Invalid timezone or inverted bands are
  refused in `load_config` (so before any fetch, exit 2 via `parser.error`).
- R-offsets: signed day distance from the release day, wrapped to -3..+3 (Thursday release:
  Mon R-3 .. Sun R+3; Monday release: Fri R-3, Sat R-2, Sun R-1, Tue R+1). Null with no
  release day.
- Length bands inclusive at both thresholds (50 and 5000 are "standard"). Quartiles, p50 and
  p90 come from `stats.percentile` (numpy linear). `seen_within_Nd` keys follow the config.
- Nulls: shares null without a denominator, 0.0 on an idle day inside an active window;
  `still_waiting` null on an empty row; follow-through share null with no engagements.
- Counting: engagements per reviewer per PR; a merge counts only as a merge; `prs_touched`
  includes approvals; a thread counts on a day only if a reviewer commented in it that day,
  at its depth as of the end of that day; an author push is significant on cumulative lines
  since the last significant push; follow-through within 14 days is inclusive, by instant;
  seen shares are over seen PRs; a PR ready after the window end stays in the cohort; a
  narrowed record never enters the cohort.
- Sections: `human` and `bot_prs`, shares per section, `bot_prs` rows have `author: None`
  and their own wait rows. No identities anywhere in the block.
- CLI: `--bunching` needs `--created` and is refused with `--prs`. Fetch order: cohort, then
  pre-window in search order. `"bunching"` joins `tiers.TIER_1`; the block is identical at
  every tier. Render headings are placeholders. PR ids are strings: "17" for one repo,
  "owner/repo#17" when pooled. One block-level `follow_through_approximate`, true for
  `forge="bitbucket"`.
- §12a: GitHub commits dated by committer date (as `reaction.py`); `narrow` keeps the
  diffstat whole, never skips it; `ForgeRecord.since` is set by the runner after `to_record`
  (`_flatten` drops envelope keys).

## B3 - module layout (new and changed)

```
retroscope/
  records.py          + ForgeRecord.since, ReviewerArm, AuthorArm
  config.py           + release_day, timezone, Bunching sub-model
  since.py            narrow()
  rawstore.py         save() refuses a narrowed payload
  metrics/__init__.py compute_pr_metrics() refuses a narrowed record
  metrics/reaction.py + reviewer_arms()     (reviewer_windows rebuilt on it)
  metrics/author.py   + author_arms()       (author_windows rebuilt on it)
  metrics/threads.py  + threads()           (analyze rebuilt on it)
  bunching/
    __init__.py       length_band, compute_bunching (fold, one record at a time)
    calendar.py       window in tz, weekday occurrences, R-offsets
    events.py         one ForgeRecord -> its dated, classified events
    sections.py       weekday series, effort, wait, first_engagements,
                      approval_merge (+ long_open)
  transports/github_http.py, bitbucket_http.py  + search_active_pr_numbers()
  run.py              --bunching wiring, search_active_pr_numbers dispatch, offline scan
  tiers.py, render.py "bunching" in TIER_1, bunching section
```

## B4 - shared types (`records.py`)

- `ForgeRecord.since: str | None = None` - ISO instant; set only on narrowed records.
- `ReviewerArm(reviewer: str, armed_at: str, engaged_at: str | None, kind: str | None)` -
  one arm of one reviewer on one PR; `kind` is the engaging event ("comment", "approval",
  "changes_requested"), None while still armed. Consumed by `reaction` and `bunching.events`.
- `AuthorArm(armed_at: str, responded_at: str | None, kind: str | None)` - one author arm
  (§4); `kind` is "push" or "reply". Consumed by `author` and `bunching.events`.

The canonical block shape is `tests/spec/_bunching.empty_block()` plus `long_open`.

## B5 - implementation order (DAG)

```
records.since --+--> rawstore refusal
                +--> compute_pr_metrics refusal
                +---------------------------------------+
config(bunching) ---------------------------------------+
since.narrow (leaf)                                     v
[pins] -> walk extraction -> armed-at-since step -> bunching/ --> run.py --> tiers+render
transports.search_active_pr_numbers (leaf) -----------------------^
```

1. `records.since` - leaf, high fanout.
2. `config` bunching keys - leaf; test_bunching_config.
3. `since.narrow` - leaf (timeutil only).
4. RawStore and `compute_pr_metrics` refusals - depend on 1.
5. Characterization pins, then extract `reviewer_arms`, `author_arms`, `threads` with NO
   behaviour change. Pin `reviewer_windows`, `author_windows`, `analyze` outputs over the
   existing fixtures first; each extraction is its own revertible step.
6. Armed-at-`since` for narrowed records - the one deliberate semantic step, isolated. Only
   reachable from bunching (step 4 keeps narrowed records out of per-PR metrics).
7. `bunching/`: calendar -> events -> sections -> fold. Blocked on the harness edits in B7.
8. `transports.search_active_pr_numbers` - leaf, may run in parallel with 1-7.
9. `run.py` wiring and the offline scan. Blocked on the discovery check in B8.
10. `tiers` + `render` - terminals.

## B6 - per-module interface

### `since.py`
- `narrow(forge, resources, since) -> dict` - a deep copy; metadata whole, undated rows kept,
  dated rows kept iff at/after `since` (compared as instants), diffstat whole, marked
  `since`. Refuses a naive or unparseable `since` with ValueError. Implied by test_since.

### `rawstore.py`, `metrics/__init__.py`
- `RawStore.save(...)` raises ValueError naming "since" when the resources are narrowed.
- `compute_pr_metrics(record, ...)` raises ValueError naming "since" when `record.since`.

### `metrics/reaction.py`, `metrics/author.py`, `metrics/threads.py`
- `reviewer_arms(record, config, now=None, *, armed_from=None) -> Iterator[ReviewerArm]` -
  the §3 walk (first author push arms regardless of size; re-arm on a significant
  cumulative push; no arming in draft or at/after terminal). `armed_from` (step 6) arms every
  armable reviewer at that instant; bunching passes `record.since`.
- `author_arms(record, config, now=None) -> Iterator[AuthorArm]` - the §4 walk.
- `threads(record) -> list[list[Comment]]` - roots (missing parent = root, as `is_root`) with
  their replies in time order; `analyze` keeps returning max depth from it.

### `bunching/`
- `length_band(length, config=None) -> "sparse" | "standard" | "verbose"`.
- `compute_bunching(records, window, config=None, forge="github", pre_window_skipped=0) -> dict`
  - `records` is any iterable, consumed once; per-record accumulators only, no list of
  records kept (memory constraint). Cohort = created in `window` read in the project tz and
  not narrowed; everything else contributes window events only.
- `calendar`: `tz(config)`, `window_bounds(window, tz)`, `occurrences(window)`,
  `release_offset(day, release_day)`.
- `events.pr_events(record, config, window) -> PREvents` (local type): reviewer comments,
  engagements (from `reviewer_arms`), approvals, merges, author comments/pushes (from
  `author_arms` and `pushes`), threads, and for cohort PRs the wait (`queue_hours`), seen
  instants and approval/merge cell. Bot handling reads the baked `is_bot` only.
- `sections`: accumulators for the weekday series, effort, wait_by_opening_day,
  first_engagements and approval_merge (+ long_open); `finish()` emits the section dict.

### `transports`
- `search_active_pr_numbers(owner, repo, before, token=None, timeout=...) -> list[int]` -
  the B1 queries; same paging, cap and error mapping as `search_pr_numbers`.

### `run.py`
- `search_active_pr_numbers(forge, owner, repo, before, token, timeout)` - dispatch like
  `_search`; the seam the CLI tests monkeypatch.
- `--bunching`: validate (`--created` required, `--prs` refused) after `load_config`; gather
  cohort, then pre-window numbers minus cohort; LookupError on a pre-window PR prints the
  skip line and counts; ForgeError still aborts. Records stream into `compute_bunching`.
- Offline `analyse --bunching`: cached envelopes for the repo created before FROM, skipping
  any whose `fetched_at` is before FROM (it cannot hold an in-window event).

## B7 - test edits required before step 7 (harness-writer, approved in principle)

- `test_bunching_cli.py:test_tier_three_has_no_per_reviewer_bunching` - asserts `"rev"` not in
  the dumped block, which the key names ("reviewer") always contain. Use a distinctive login
  (e.g. `alice`) in the CLI fixture.
- `test_bunching_series.py:test_force_bot_config_excludes_comment` and
  `test_bunching_bots.py:test_force_bot_author_makes_a_bot_pr` - build the records with
  `is_bot` baked (or via `to_record(raw, config=...)`); bunching never re-derives bots.
- Rework always an int: `_bunching.ZERO_EFFORT["rework_after_gap"]` -> 0, and
  `test_weekday_without_reviewer_activity_has_null_effort` expects 0 for that field.
- Add `long_open` to `zero_section` and cases for it (threshold edge, drafts, merged
  excluded, pre-window excluded, config key).
- merge_rate closed-only: check the existing cases with open PRs against the new denominator.

## B8 - pre-implementation decisions / checks

- **Discovery superset check (blocks step 9).** GitHub's docs define `updated:` but not what
  counts as an update. Empirically, on astral-sh/ruff for one past month: fetch the PRs
  created in the prior 3 months whole, list those with an event inside the month, and
  confirm every one is returned by `created:<FROM updated:>=FROM`. If any is missing, stop
  and return to the user; do not paper over it.
- Bitbucket `updated_on` gets the same check when Bitbucket bunching is first run on real
  data; until then it is an inference.

## B9 - deferred

- Bitbucket `since=` early stop (5 strict xfails in test_since stay red).
- Offline vs fetched `pre_window_skipped`: a pre-window 404 counts on the fetching run but
  is simply absent offline (0). Accepted difference; untested.
- The raw-cache memory wall (board step 3): the fold is streaming, but `_gather_cached`
  reading at multi-GB scale is untested.

## B10 - tracer bullet assessment

Not recommended. The seams that cross modules are all pinned: `run` -> `compute_bunching`
by the CLI tests (fake transport, full block asserted), `compute_bunching` by five unit
files, the walk primitives by characterization pins over existing outputs. The one real
uncertainty is external (GitHub `updated:` semantics), which a tracer would not resolve any
better than the B8 check, so that check gates step 9 instead.
