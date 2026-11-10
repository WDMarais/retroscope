# retroscope — behavioral spec

Forge-neutral throughout.

---

## Settled decisions (confirmed, not re-litigated)

1. **Whole population by default** — OPEN + MERGED + DECLINED. Opt-out filter available.
2. **Censored metrics for unresolved PRs** — OPEN with no first comment: `queue = now − opened_at` (growing lower bound), never null.
3. **Distribution over single number** — every duration: median + p90 + mean reported together. Mean≫median gap is itself a reported signal. Plus: a post-processing pass that mechanically flags common single-field misinferences.
4. **Three-bucket latency** — `queue` (opened → first non-author comment), `active_review` (first comment → first approval), `release_wait` (first approval → merged). Thresholds configurable. Approval-round tracking (see below) extends this model.
5. **`time_to_approval` separate + approval coverage reported** — PRs that merge without a formal approval are not silently included in approval stats.
6. **Spearman + size-binned medians for size↔latency** — never Pearson scalar. Output includes `"method": "SPEARMAN"` (or equivalent) for self-documentation.
7. **First-class `cycle_open_to_merge`** — wall-clock from opened to merged (or opened to now for unmerged).
8. **Thread structure consumed** — `parent`/`inline` used for engagement/re-engagement analysis.
9. **Anonymised by default** — reviewer/author → stable opaque codes; identifying fields dropped. De-anonymised mode opt-in. Not an architectural pillar: a read-time projection subsumed by output-granularity tiers. See §"Two consumers" / §"Output granularity" / §14.

## Settled decisions — 2026-07-18

Homes noted.

10. **Latency = three-bucket, configurable-K anchor.** `release_wait = K-th standing approval → merged`,
    `K = required_approvals` (config, default 1). K=1 is first-approval, K=2 a two-approval
    consensus: one formula. Reaction-time is a *separate lens*. → §2a, §3.
11. **Output granularity is a first-class three-tier axis** (team-aggregate / self-vs-baseline /
    identified-ranking); default tier 1, tier 3 gated + never on shareable surfaces. Anonymisation is
    a projection over a real substrate, *hygiene not anonymity*. Release decision (OSS or not) is out
    of scope. → §"Two consumers", §"Output granularity".
12. **"Reviewed a PR" is a pluggable seam.** Default: binary engagement (standing approval OR ≥1 live
    comment). Built-in alt: density-weighted (`≥1 comment / N LOC`, N config). Custom function slots in.
    No hardcoded LOC-per-comment gate. `reviewed_loc` credit + leverage both call *through* the
    seam. → §6.
13. **Zero-duration policy: real zeros kept, negatives excluded + flagged.** A genuine `0.0h` (instant
    pickup, approve-and-merge) stays in the median — dropping it is survivor-bias-in-miniature.
    *Negative* durations (post-merge-approval artifacts) are excluded and flagged `data_quality`, never
    silently clamped to 0. Missing endpoint → never a zero (§1 / §3 genuine-zero guard). → §5, §3.
14. **`sitting` 8h-gap heuristic — DROPPED from core.** Unvalidated arbitrary constant; return-visit
    counting is covered observably by §3 windows (push→response cycles) + §2i `re_engagement_count`.
    Resurrect as an analysis probe only if a real need appears.
15. **`compute_review_leverage` — kept opt-in, SELF-only, tier-2, hard-labelled "association not
    causation."** Never promoted to a team ranking (that is tier 3). The real *longitudinal* leverage
    stays out of scope. → §6.
16. **Size bands = a 6-band set** (`≤50/150/300/600/1200`), config. → §2f.
17. **`stall_hours` = config (default 48), measured in the response-time clock** (business-hours if
    weekends excluded — a weekend alone must not trip "stalled"). → §3.
18. **Re-arm requires a *significant* push** (§2a threshold); at most one open window per reviewer;
    live bursts coalesce to one engagement. No new time constant. → §3.

---

## Two consumers — one substrate, one projection axis

> The split is **by consumer**, not by depth or anonymisation: (1) batch aggregation is not
> shallow — second-order metrics (§6) require retaining per-observation rows, i.e. depth inside a
> cohort run; (2) anonymisation is not a mode axis — it is a read-time projection over one real
> substrate. A separate **output-granularity** axis is first-class.

**Consumer A — single-PR, agent-facing** (`get`, `find`, `strip`): one PR, full comment content,
thread structure, line-range anchoring (forge-specific enrichment). Assumes the reviewer has code
checked out locally — diff hunks are NOT fetched (callsite archaeology happens on-disk). Feeds
blind-reviewer / context-reviewer. Names are contextually useful here ("Alice said this").

**Consumer B — cohort analytic** (`metrics`, `batch`, dashboard, MCP): many PRs, statistical.
Consumes the same record substrate; **not** a shallow slice — it retains per-PR / per-(reviewer,PR)
observation rows through aggregation (late aggregation) because a ratio of medians is
not the median of ratios. Feeds aggregate reporting, the dashboard, and the MCP analytics surface.

Both consume the same forge-neutral record substrate. The difference is **which projection they
read**, not two pipelines and not a depth cut.

### Output granularity — a first-class, constrained axis (three tiers)

Internally the tool computes per-reviewer rows (unavoidable — a distribution requires them). What
**escapes to a rendered artifact** is a separate, constrained choice. Three tiers, not equally
tone-safe:

| Tier | Emits | Default? | Shareable / dashboard? | Identity in output |
|---|---|---|---|---|
| **1 — team-aggregate / process** | distribution of queue/service, shape mix, *where in the pipeline* balls drop | **yes** | yes | none |
| **2 — self-vs-baseline** | one person (SELF) against the anonymised team distribution | opt-in | self-only | SELF only |
| **3 — identified ranking** | every reviewer named + ranked against each other | gated flag | **no — excluded** | all |

- Tier 1 is the default and the only fully-shareable surface. The dashboard renders tier 1 (and
  tier-2-for-yourself); it **never** renders tier 3. "Shareable" means tier 1.
- Tier 3 is a deliberate, clearly-labelled, **local-only** mode for self-diagnosis; it is not a
  default and not rendered to any artifact meant to leave the machine.
- **Accepted non-goal:** because tier-1 aggregation entails the per-reviewer compute, the tier-3
  *capability* logically exists and any fork can surface it — as with any PR-analytics tool. The
  guard is friction + defaults + not-rendering-to-shareable-surfaces, **not** cryptographic
  prevention. Goal: don't make the indictment view trivial or default. Not: make it impossible.

### Anonymisation is subsumed by output granularity

Anonymisation is **not** an architectural pillar and **not** a storage concern. Real canonical
names live in the 0700 de-anon substrate (required anyway for the one-canonical-person normalisation,
§1d, and for legitimate "who is R1 on my own team" de-anon). Anonymisation is a **read-time
projection**; protection comes from *what granularity is emitted* (the tier above), not from hashing
names inside a ranking that tier 1 never renders. It is **disclosure hygiene, not anonymity** —
re-identification is trivial on public data and only hard, never impossible, on private data.
Storage-layer name-hashing is rejected: false security (reversible over a known participant list),
it fights the canonical-person contract, and it forecloses legitimate de-anon. See §14.

> **Release decision (open-source / share / private) is explicitly OUT OF SCOPE for this spec.**
> The three-tier build de-risks every release outcome and forecloses none; the tool is worth
> building for private use alone. Decide release later, not under time pressure.

## Subsystems

> Nine subsystems. Sections below are numbered in reading order (§1–§16); this list is the
> logical index — each subsystem's section number is shown in brackets.

1. **Record ingestion** [§1] — normalise forge-specific payloads to one forge-neutral record substrate
2. **PR discovery** (`find`) [§13] — locate PRs across repos by ticket slug via branch naming convention; finder-strategy extension point
3. **Per-PR metric computation** [§2] — durations (three-bucket §2a), shape, size, thread, approval rounds — one PR at a time
4. **Reviewer reaction-time / blocking** [§3] — per-(reviewer,PR) arm/disarm windows; response time, unresolved/superseded rates
5. **Author-response mirror** [§4] — the author-side arm/disarm; asymmetric (no stall excuse)
6. **Cross-PR aggregation** [§5] — distributions, by-reviewer, by-author, shape distribution; late aggregation over retained rows; analysis-time lenses (`by_lens`) [§5a]
7. **Second-order / relational metrics** [§6] — author-share, head-to-head, scrutiny ratio, seeder/feeder, longitudinal — per-observation, causation not asserted
8. **Strip** [§10] — forge-agnostic; named profiles + per-field override; feeds single-PR agent consumption
9. **Output / display / dashboard** [§7] — three-tier granularity (§"Output granularity"); JSON + display + dashboard; method metadata; MCP surface

---

## 1. Record ingestion

### 1a. Forge-neutral record shape

The record contract between backends and the metrics layer. Backends produce it; metrics/strip consume it without seeing forge details. Designed as the genuine GitHub ∩ Bitbucket intersection — not inherited from Bitbucket.

**Forge-neutral core** (all backends must produce):
```
metadata:
  id, author, state (MERGED|OPEN|DECLINED|DRAFT),
  created_on, merged_on (null if unmerged),
  reviewers[],          # accounts listed as reviewers at open time
  repo | null,          # "owner/name"; a PR's identity is (repo, id) — numbers repeat across repos
  title | null,         # as at snapshot (titles get edited) — a lens input (§5a)
  target_branch | null  # GitHub base.ref, Bitbucket destination.branch.name (§5a)

comments[]:
  id, author, content, created_on, updated_on,
  is_bot: bool,         # normalised from forge type + pattern + user config
  is_inline: bool,      # true if anchored to a file
  path: str | null,     # file path if is_inline, else null — line range dropped
  parent_id: id | null, # reply linkage → thread reconstruction
  resolution: { resolved_at: timestamp } | null  # null if unresolved or forge doesn't track

activity[]:             # forge-neutral event vocabulary (see 1b)

diffstat:
  files[]: { path, lines_added, lines_removed }
  totals:  { lines_added, lines_removed, lines_changed, file_count }
```

**Forge-specific enrichment** (optional, forge-dependent — metrics layer ignores):
```
bitbucket:
  tasks[]: { id, description, resolved: bool, created_on, resolved_on | null }
  # "open tasks at merge" is a Bitbucket-only shape signal

github:
  # no current enrichment fields — unresolved_change_requests derivable from activity feed
```

### 1b. Activity event vocabulary

All events carry `{ type, actor: { id, is_bot }, timestamp }`.

Forge-neutral event types:
- `approval` — reviewer approves (Bitbucket: Approved status; GitHub: APPROVED review)
- `changes_requested` — reviewer blocks / needs work (Bitbucket: Needs Work status; GitHub: CHANGES_REQUESTED review)
- `state_change` — `{ from, to }` — MERGED, DECLINED, DRAFT, OPEN transitions
- `push` — `{ lines_added, lines_removed, is_merge_from_base: bool, commit_author }` — `actor` is **who pushed** (§1h), `commit_author` who wrote it; a non-author push is recorded but is not the author iterating (§1h)
- `force_push` — the branch history was rewritten (actor = who force-pushed, §1h)

`unresolved_change_requests` dropped from GitHub enrichment block — derivable from activity feed.

```
# Non-author push after approval (rare, high-signal)
push event, actor.id ≠ pr.author.id, after approval event
  → flagged: non_author_push_after_approval: true
  → NOT counted toward the approval-round line count (§1h, 2026-09-26)

# Approval after merge (GitHub data quality issue)
approval event, timestamp > merged_on
  → approval_after_merge: true on per-PR record
  → NOT used as active_review end anchor
  → surfaced explicitly, not silently dropped

# changes_requested cleared by subsequent approval
changes_requested at T1, approval at T2 (same reviewer)
  → active changes_requested count decremented
  → per-PR: change_request_rounds tracked (how many times reviewer cycled)

# Merge from base excluded from push cumulative
push event, is_merge_from_base: true
  → not counted toward approval round threshold
  → still recorded in activity feed
```

### 1c. Bot identification at ingestion

See section 2f for detection logic. `is_bot` resolved at ingestion time and written into every account reference in the record. The metrics layer never re-derives it.

```
# GitHub bot via forge type
raw: { login: "dependabot[bot]", type: "Bot" }
  → normalised account: { id: "dependabot[bot]", is_bot: true }

# Bitbucket automation via name pattern
raw: { display_name: "CI Runner", account_id: "..." }
  → pattern "runner" not in default set → is_bot: false
  → if "CI Runner" in force-bot list → is_bot: true

# Force-human override wins all signals
raw: { display_name: "Robotic Tim", type: "User" }
  → pattern match fires → is_bot: true
  → "Robotic Tim" in force-human list → is_bot: false (override)
```

### 1d. One canonical person (identity normalization)

The same human appears in **many spellings** across the raw payload: `metadata.author` (bare
string), `reviewers[].name`, `activity…added[].display_name`, `comments[].user.display_name`, and a
comment author alone can arrive in four shapes (`user.display_name` / `author.display_name` /
`author.user.display_name` / `author.raw`). The typed record defines **one canonical person** and
each backend maps every reference to it **at ingestion**. Anonymization then projects *that one*
identity (**one canonical coder**, with a hash truncation wide enough to keep collision risk low
over a large org).

```
# All four spellings normalise to one identity at ingestion
author "j.doe", reviewer "Jane Doe", comment user.display_name "jane", added[].display_name "Jane D."
  → all → person(id: canonical, code: R1)   # no comments silently dropped cross-forge
```

### 1e. One canonical "live comment" predicate

Two different filters would let a *deleted* early comment set first-review (ending queue) yet
never appear in counts. **One predicate everywhere:** a comment is
**live iff not `pending` and not `deleted`.** First-engagement, counts, thread reconstruction, and
strip all use it.

```
# Deleted early comment does NOT set first-review
comment#1 deleted (was earliest), comment#2 live at T2
  → first_engagement = T2 (not the retracted comment#1); comment#1 absent from counts too
```

### 1f. Snapshot (`fetched_at`) + cohort membership

Three separate axes:
- **Membership** — `metadata.created_on`, fixed at creation, never moves. Cohort is gated on
  `created_on`, **not `updated_on`**: `updated_on` moves on any touch, so an `updated_on` window
  sheds exactly the long-lived, still-churning PRs on a re-run (survivorship bias). The canonical
  gate.
- **Snapshot** — `metadata.fetched_at`, the "now" that censored observations resolve against.
  **Always-present cohort artifact, recorded *with* the output** (threaded as `fetched_at=`
  into the response-time functions). A re-run's snapshot *should* move (less censoring = better
  estimate, not drift) — pin membership, let snapshot move, record both.
- **Horizon** — fixed N-days-after-creation follow-up, to compare cohorts observed for different
  lengths. *Not yet implemented; named in the contract.*

### 1g. Reviewer provenance (PROMOTED to first-class)

A core primitive, not analysis clutter: several analyses hinge on it. Per assigned reviewer: `origin ∈ {round_robin, author_picked, escalated,
roster}` + `assigned_at` (from the `reviewers.added` activity events), with the **auto/hand split
precomputed**: `auto = round_robin ∪ roster`, `hand = author_picked ∪ escalated`. Lives in the
record (or a documented per-PR computed block), so consumers stop re-deriving the split by
string-matching.

```
# Assignment provenance drives the exogenous/selected cut
reviewer added by round-robin bot at T0 → { origin: round_robin, assigned_at: T0, selection: auto }
reviewer @-mentioned by author at T1     → { origin: author_picked, assigned_at: T1, selection: hand }
```

### 1h. Who pushed, who closed — capture wide, interpret provisionally

*(Settled 2026-09-26, from the Django probe: a maintainer who rebases or finishes a
contributor's commits before landing them looked like the author iterating, and a bot
closing PRs that fail a checklist looked like reviewers declining them.)*

**Capture.** The raw cache keeps, whole: GitHub's `/pulls/{pr}/commits`, the issues
timeline (force-push / merge / close events and their actors), and the repo's Actions
workflow runs for the PR's head branch (`rawstore` format 3; a run is kept minus the
repository objects and URLs, which repeat the same data on every run). Readings of
that data live in the backend and metrics, so **changing an interpretation below never
needs a refetch.**

**Pushes come from events, not from commit state** *(revised 2026-09-27)*. A commit
list is the branch as it ended: a rebase or force-push rewrites commit dates and
committers and drops earlier pushes (django#21478: 1 surviving commit, 11 force-pushes,
13 pushes). GitHub's PR APIs have no plain push event, but each push starts CI, and a
workflow run keeps the pushed head SHA, when, and who pushed it — rewrites don't touch it.
- **Runs source** (preferred): runs with `event: pull_request` or `pull_request_target`
  (both carry the PR head SHA) from the PR's head repo and head branch, created from PR
  open to its close. One `push` per distinct head SHA, at its first run's `created_at`,
  `actor` = the run's `actor` (the pusher; a re-run changes only `triggering_actor`).
  `is_merge_from_base` when that SHA is a ≥2-parent commit in the commit list (a
  rewritten-away merge is not recognised). **Opening push:** the head the PR opened with
  was pushed by the author for review; when no run lands within 10 minutes of open
  (CI skipped it), a `push` by the author at `created_on` stands in for it.
- **Commits source** (fallback when no run matches — no Actions, or a pre-format-3
  cache entry): one `push` per commit at its committer date, `actor` = the commit's
  GitHub committer, except GitHub's `web-flow` committer (UI edits, applied
  suggestions, "update branch") where it is the commit's author; the PR author when
  neither is a linked account.
- `commit_author` (commits source) keeps who wrote the commit. A bot pusher (e.g.
  pre-commit-ci) has `is_bot` set by §2h. `metadata.push_source` = `runs | commits`
  (`null`: no pushes seen).
- `force_push` events carry who force-pushed and when (timeline
  `head_ref_force_pushed`), whichever source the pushes came from.
- The terminal `state_change` carries **who merged** / **who closed** (timeline
  `merged` / `closed` actor) instead of the PR author.
- Limits, stated not hidden: GitHub reports no per-push line counts (push
  `lines_added/removed` are 0, so the §2b significant-push rule cannot fire on GitHub;
  the runs keep each push's before/after SHA, so counts can be fetched later if a rule
  needs them). Runs miss pushes CI skipped (`[skip ci]`, path filters).

**Interpretation (provisional — revisit freely; the data is kept).**
- An **author push** is a push by the PR author, not a merge from base. Only author
  pushes arm reviewer windows (§3), void standing approvals (§2a) and open approval
  rounds (§2b). A push by anyone else — maintainer, co-contributor, bot — is landing
  or assisting work, not the author iterating. It still counts as activity (a PR
  someone pushed to is not dormant/stalled).
- `maintainer_pushes` per PR = non-author, non-bot, non-base pushes.
- `push_history_lost` per PR = pushes came from commits **and** the branch was
  force-pushed: its push-derived timings (arming, iteration) rest on rewritten commit
  dates and should be read with care. With the runs source a force-push loses nothing.
- **Rejected** = closed without merging (state `DECLINED`), split by closer:
  `rejected_by: person | bot`, read off the terminal `state_change` actor (`null` when
  it carries no id — a GitHub cache entry older than format 2). Bitbucket reads the
  closer off the status-change update (§1i).

```
run on sha s1 by contrib, 3 more runs on s1, run on s2 by fellow
                              → push{s1, actor: contrib}, push{s2, actor: fellow}: 2 pushes, 1 author push
no runs; contributor commits c1, fellow rebases → c1' (author=contrib, committer=fellow)
                              → push{actor: fellow, commit_author: contrib}: not an author push
no runs; applied suggestion (author=rev, committer=web-flow) → push{actor: rev}
no runs + a force_push        → push_history_lost: true
closed by github-actions[bot] → rejected_by: bot
closed by a maintainer        → rejected_by: person
```

*Deferred:* superseded-PR linking (a PR closed because another replaced it) — a
superseding PR's short life roughly nets out on average; per-push line counts (one
request per commit).

### 1i. Bitbucket readings

*(Settled 2026-11-04, from public `atlassian/atlassian-connect-express` PRs 546, 561
and 340.)* The Bitbucket backend reads the API's own shapes. Its raw input is the PR
object with four lists spread on top: `activity` (the `/activity` feed), `comments`,
`diffstat` and `commits` (`/commits`, the branch as it ended). The activity feed comes
newest first. The backend sorts by date itself and never relies on feed order.

Every `update` row is a snapshot of the PR at that moment: `state`, `draft`, `author`
(who caused the row), `date`, `source.commit.hash` (the head), and `changes` (what this
row changed, `{field: {old, new}}`, or `{reviewers: {added, removed}}`). Most rows change
nothing but the head, and some change nothing at all (duplicate rows at one timestamp). Rows and the PR's `merge_commit` carry
12-character abbreviated hashes, `/commits` full ones: a head matches the commit it
abbreviates.

- **State.** `OPEN` with `draft: true` → `DRAFT`. `SUPERSEDED` → `DECLINED`. The API has
  no merge time. `merged_on` is the date of the update whose `changes.status.new` is
  `fulfilled`, else the date of the first `MERGED` update.
- **State changes.** Only rows with `changes.status` emit one: `fulfilled` → `MERGED`,
  `rejected` or `superseded` → `DECLINED`. The actor is the row's `author`, who merged
  or declined it (it matches the PR's `closed_by`). A row with no status change never
  emits a `state_change`, whatever its `state` says.
- **Draft.** `changes.draft` `{old: true, new: false}` → `state_change DRAFT→OPEN`, and
  the reverse → `OPEN→DRAFT`, at the row's date (§2c). A PR opened in draft has no
  opening transition; §2c's opened-in-draft reading covers it.
- **Approvals.** `approval {date, user}` → `approval`. `changes_requested {date, user}` →
  `changes_requested` (same shape, plus a `pullrequest` stub; seen on
  atlassian/forge-bitbucket-pull-request-title-validator PR 239).
  `approval_after_merge` as on GitHub.
- **Pushes** (`push_source: updates`). Walk the rows oldest first. The first row's head
  is the opening push. Each later row whose head differs from the previous row's is a
  push. Actor is the row's `author`, at the row's date. A row with the same head pushes
  nothing. `is_merge_from_base` when the head is a commit with ≥2 parents in `commits`,
  other than the PR's own `merge_commit`. `commit_author` is the matching commit's
  `author.user` account id, else its `author.raw`, else null. Line counts are 0 (as on
  GitHub). Like the runs source, rows survive a rebase: push history is never lost.
  No row carries a head → `push_source: null`, no pushes.
- **Force pushes** (approximate). A push whose *previous* head is not among `commits`
  also emits a `force_push` at the same time and actor: that head was rewritten away.
  A later rewrite can make an earlier fast-forward push look forced, so this over-counts.
  No metric reads it on update-sourced pushes (§1h `push_history_lost` needs the commits
  source); it is kept as recorded data.
- **Reviewers.** The roster is the PR's `reviewers` plus anyone named in a
  `changes.reviewers.added`. Per reviewer, the earliest row that adds or removes them
  decides (§1g):
  - added by a bot → `round_robin`/auto
  - added by the PR author within 60 seconds of `created_on` → `roster`/auto. Bitbucket
    files default reviewers as the author's adds at creation, and the API can't tell them
    from the author's own picks in the create form; read as auto.
  - added by the PR author later → `author_picked`/hand
  - added by anyone else, themselves included → `escalated`/hand
  - no add, or the earliest row removes them → `roster`/auto at `created_on`
  `assigned_at` is that row's date. A reviewer added and later removed stays on the
  roster: they were assigned.
- **Bots** (§2h layer 1). An account with `type: app_user` is a bot.
- **Inline anchors.** `inline.from` is the line in the old file and `inline.to` the line
  in the new file, either may be null. They land in the enrichment block as
  `from_line`/`to_line` (§12), never in the neutral comment.

```
update rows (oldest first): head h1 @T0 by A; reviewers added [R1,R2] @T0+1s by A;
  head h1 @T1 (title edit); head h2 @T2 by A; head h3 @T3 by M; status open→fulfilled @T4 by M
                              → pushes h1@T0 (A), h2@T2 (A), h3@T3 (M): 3 pushes, 2 author pushes
                              → R1, R2 roster/auto at T0+1s; state_change OPEN→MERGED by M, merged_on T4
row with state OPEN, no changes, same head → no event at all
status open→rejected by a bot → rejected_by: bot
draft {old: true, new: false} @T5 → state_change DRAFT→OPEN @T5
reviewer R3 added by A two hours after open → author_picked/hand, assigned_at then
R4 adds themselves                         → escalated/hand
heads h1, h2, h3; commits list holds h1 and h3 only → force_push at h3's push (h2 rewritten away)
head h4 is a 2-parent commit (base merged in) → push{is_merge_from_base: true}
the PR's merge_commit appears in commits    → never a push
comment by { type: app_user, display_name: "Code Reviewer" } → is_bot: true
```

---

## 2. Per-PR metric computation

### 2a. Three-bucket latency (configurable-K anchor)

> The canonical PR-level decomposition is three buckets, with the review→release boundary
> anchored on the **K-th standing approval**, `K = required_approvals` (config, **default 1**).
> K=1 is a first-approval model, K=2 a two-approval consensus — one formula. `service` survives
> only as a derived convenience field (`= active_review + release_wait`). The per-reviewer
> reaction-time model is a **separate lens** (§3), never folded in here.

**Definitions.** All reviewer-facing clocks subtract draft windows (§2c) and, if configured,
weekend windows (§2d):
```
queue         = ready → first non-author, non-bot comment       (ready = opened, or re-ready; §2c)
active_review = first comment → K-th STANDING approval
release_wait  = K-th standing approval → merged
service       = active_review + release_wait                    (derived; convenience only)
cycle_open_to_merge = ready → merged (wall-clock; §7 settled)
time_to_approval = ready → FIRST approval                       (always K=1; coverage signal, not the anchor)
```

**Standing approval / stale-on-push.** An approval is *standing* iff no **significant** post-approval
push (the §2b threshold: cumulative ≥ `min(5% of PR lines, 50)`, excluding base-branch merges) has
landed since. A significant push voids prior approvals toward the K-count *and* opens a new approval
round (§2b) — same mechanism, two names unified. Drip pushes and base merges do neither.

```
# Basic healthy review (K=1 default)
opened 10:00, first non-author comment 12:00, first approval 16:00, merged next release
  → queue=2h, active_review=4h, release_wait=(merged_at − 16:00)
  → cycle = queue+active_review+release_wait; service = active_review+release_wait (derived)

# Two-approval policy (K=2 configured)
first comment 12:00, approval#1 16:00, approval#2 (standing) 18:00, merged next release
  → active_review = 12:00 → 18:00 (ends at 2nd standing approval, NOT the 1st)
  → release_wait = 18:00 → merged;  time_to_approval = ready → 16:00 (still first approval)

# Merged below required approvals (K=2, only 1 approval ever)
first comment 12:00, approval#1 16:00, merged 20:00, no 2nd approval
  → active_review = 12:00 → 20:00 (runs to merge; no K-th anchor)
  → release_wait = null; flagged merged_below_required_approvals=true (governance signal)

# Stale-on-push voids a standing approval (K=1)
comment 12:00, approval 16:00, significant push (80 lines, PR=400) 18:00, re-approval 22:00, merged
  → the 16:00 approval is NOT standing (voided by the 18:00 push)
  → active_review = 12:00 → 22:00 (ends at the re-approval, the standing K-th)
  → release_wait = 22:00 → merged; approval_round_count=2 (§2b)

# OPEN, no comments yet (censored)
opened 30d ago, zero non-author comments, still OPEN
  → queue=30d (lower bound, marked censored=true), active_review=null, release_wait=null
  → cycle_open_to_merge=30d, time_to_approval=30d (lower bounds; censored_stats lists every
    stat whose clock is still running — per stat, not per PR)

# OPEN, has comments, no approval yet (censored)
opened 20d ago, first comment at +2d, no approval yet, still OPEN
  → queue=2d, active_review=18d (growing lower bound, censored=true), release_wait=null
  → queue is COMPLETE (not in censored_stats); active_review, service, time_to_approval,
    cycle_open_to_merge are censored

# No approval event at all, merged anyway
merged, non-author comments present, no approval event recorded
  → queue computed normally; active_review runs first_comment → merged (no anchor)
  → time_to_approval=null; approval_coverage miss; release_wait=null

# Comments arrive out of timestamp order
comments list not chronological
  → first_engagement = min(comment.timestamp) where comment.author ≠ pr.author and not bot
  → NOT list[0]
```

### 2b. Approval round tracking

> **Load-bearing:** §2a stale-on-push and §3 re-arm/burst-coalescing all key on the
> significant-push threshold below.

A **significant post-approval push** resets the review clock and opens a new approval round.
**This is the same mechanism as stale-on-push (§2a):** a significant push both opens a new round
*and* voids standing approvals toward the K-count. One threshold governs both.

**Significant push threshold:** `min(5% of PR total lines at time of push, 50 lines)`
- "PR total lines" = lines_added + lines_removed in the diffstat at that point
- Cumulative across all pushes since last approval event (no drip-feeding)
- **Exclude:** merges from the base branch (syncing with main/master)
- **Include:** all other pushes (direct pushes, merges from other branches)
- When threshold crossed: record new round start, reset cumulative counter
- A cumulative of 0 lines never crosses: a PR whose diffstat totals 0 lines (binary or
  rename-only) has threshold 0, which would otherwise make every push significant

```
# Single-round PR (no significant post-approval push)
approved at T1, no pushes after → approval_rounds=[{start: opened_at, approved_at: T1}]
  → 1 round, simple case

# Two-round PR: significant push after first approval
PR=200 lines, approved at T1, push of 15 lines at T2 (15 > min(10,50)=10 → triggered)
  → approval_rounds=[{start: opened_at, approved_at: T1},
                     {start: T2, approved_at: T3_if_present}]
  → flagged: approval_round_count=2

# Zero-line PR (diffstat 0 lines, threshold 0)
approved at T1, push of 0 lines at T2
  → not significant: no new round, approval still standing
approved at T1, push of 1 line at T2
  → significant (1 >= 0): new round at T2

# Cumulative trigger (drip pushes can't evade threshold)
PR=200 lines (threshold=10), approved at T1
  → push of 8 lines at T2 (cumulative=8, not triggered)
  → push of 5 lines at T3 (cumulative=13 > 10, triggered)
  → new round starts at T3

# Base-branch merge excluded
approved at T1, merge-from-base at T2 (0 lines net attribution), push of 4 lines at T3
  → only T3 push counts toward cumulative; if below threshold, no new round

# Multi-round signal
PR with 5 approval rounds, net linecount grew 160% across all rounds
  → approval_round_count=5, linecount_growth_pct=160
  → flagged for analyst attention; shape and bucket splits reported per original anchors

# Post-merge approval (GitHub-specific data quality)
approval event recorded after merged_at
  → flagged: approval_after_merge=true on per-PR record
  → NOT used as active_review end anchor
  → NOT silently dropped — surfaced explicitly
```

### 2c. Draft-time exclusion (reviewer clocks only)

*(Settled, real-data-validated. "A PR in draft is not asking to be reviewed, so it is in nobody's
queue.")* `_draft_intervals` reconstructs the windows a PR spent in draft from the forge's
`changes.draft` transition events. **Every reviewer-facing clock subtracts draft:** `queue`,
`active_review`, `time_to_approval`, and the §3 per-reviewer windows.

- **Intervals, not a single `ready_at`** — re-drafting is real; a PR pulled back for rework must not
  accrue *service* time while it sits. A push in draft doesn't arm (§3); the **re-ready** does.
- **Asymmetric:** the **author clock keeps draft time** (§4) — a re-draft is the author taking the
  work back.
- **Still-in-draft → `queue_hours = None`**, not a censored wait (never entered the queue; ageing it
  invents a wait nobody was asked to serve).
- **Only transition events reveal history:** a merged PR's `draft` flag reads `false` regardless of
  its past. Backends capture `draft` as a current bool *and* must emit the transitions. **GitHub gap:**
  it doesn't yet emit `changes.draft` (its `ready_for_review` timeline event needs fetching) → GitHub
  records currently fall back to `created_on` (the old, wrong behaviour). Contract carries a
  backend-supplied `metadata.ready_at` hook as the escape route.

```
# Opened in draft, readied later
created (draft) T0, ready T0+2d, first comment T0+2d+3h
  → queue = 3h (NOT 2d+3h — the 2 draft days are nobody's queue)

# Re-draft during review doesn't bill the reviewer
first comment T0, re-drafted T0+5h for rework, re-readied T0+3d, approved T0+3d+2h
  → active_review excludes the [T0+5h, T0+3d] draft window; redraft_count=1

# Still in draft at snapshot
created (draft) T0, still draft at fetched_at
  → queue_hours = None (unopened_draft); not censored
```

### 2d. Weekend exclusion (policy, off by default)

*(Settled policy choice — not a cleanup.)* Off by default. `exclude_weekends` (config) or
`--exclude-weekends` (one run) subtracts a configured weekend window from **every** latency clock,
making it business-time instead of wall-clock. **Both readings are legitimate and answer different
questions** — wall-clock is "how long did the author actually wait", business-time is "how much
working time did this sit." It is *not* neutral: subtracting weekends neutralises weekend work,
not-subtracting rewards it. There is no abstaining option — pick deliberately.

- **Window lives in config, never source** (`resolve_weekend_window((start_hour, end_hour))`); it
  should be the **conservative intersection** of the team's working zones — hours when *everyone* is
  definitely off — so a span never loses somebody's workday.
- **Excluded from the author clock too** (§4) — nobody is working, so it is not time the author is
  sitting on anything. This does *not* break the draft/dormant asymmetry: draft/dormant is the author
  holding the work; a weekend is the calendar.
- **`_merged_overlap` unions draft ∪ weekend before subtracting** — a weekend inside a draft window
  is never double-subtracted.
- **Effect is bounded, not a constant offset:** the excluded window is 39/168 calendar hours, so as
  spans grow the delta converges on a **~23% asymptote**. The diagnostic is the *deviation from the
  asymptote* — a reviewer far above ~23% is weekend-loaded (slow cases cluster against Fridays); one
  at or below it is uniformly slow. Reading the raw drop as "weekend noise" gets this backwards.
- Per-dev working-zone inference (reclaiming weekend shoulders per-person) is a **later refinement**,
  deliberately not a single global window yet.

```
# Weekend inside the span (business-time)
first comment Fri 15:00, approval Mon 10:00; weekend window configured
  → active_review wall-clock ≈ 67h; business-time ≈ 19h (Sat+Sun subtracted once)

# Weekend nested in a draft window — not double-counted
draft [Fri 12:00 → Tue 09:00] fully contains the weekend
  → union subtracts the span once; weekend does not subtract again
```

### 2e. PR-shape classification

Every PR gets exactly one `shape` label.

**Per-stage age flags** (independent of shape — applied to all PRs):
```
queue flag:         queue_windows > 1  OR  queue_days > 5
  # calendar fallback catches Friday-release → nobody looked until Tuesday
  # fires even without cadence configured (days threshold always available)
active_review flag: active_review_windows > 2
release_wait flag:  release_wait_windows > 1  (configurable)
```
All thresholds configurable. Flags emitted alongside shape label, not instead of it.

**Comment-bearing PRs** (has ≥ 1 non-author, non-bot comment):
```
# Churn — contested, lots of back-and-forth
non_author_comments > 10  AND  active_review_windows > 2
  → shape: churn

merged, 17 comments over 30d active_review
  → shape: churn

# Deferral — few comments, long cycle (sat between turns)
non_author_comments ≤ 3  AND  active_review_windows > 2
  → shape: deferral  (NOT churn — long cycle, near-zero discussion)

merged, 1 comment, cycle spanning 3 release windows
  → shape: deferral

# Healthy — everything else (comment-bearing, within thresholds)
non_author_comments present, active_review_windows ≤ 2
  → shape: healthy_review

non_author_comments > 10 but active_review_windows ≤ 2  (lively but fast)
  → shape: healthy_review
```

**No-comment PRs (zero non-author, non-bot comments):**
```
merged, fast, small (≤ trivial band: lines_changed ≤ 50, see 2d)
  → shape: trivial_rubber_stamp   # fine

merged, fast, non-trivial size, addition-heavy
  → shape: unscrutinised_rubber_stamp   # flag

merged, long cycle, no discussion
  → shape: deferred_then_waved   # deferral + no scrutiny

merged, no comment AND no approval event
  → shape: silent_merge   # governance gap

OPEN, no comment, censored age
  → shape: never_engaged   # zombie / queue abandonment

DECLINED, low/zero comment
  → shape: superseded   # workflow noise; usually benign

DECLINED, rejected_by: bot   (checked first, whatever the comments)
  → shape: bot_closed   # closed by automation (checklist, stale bot), not a review decision

# Mechanical detection (not flagged as unscrutinised regardless of size)
merged, 0 comments, 40,000 lines, 0 added / 40,000 removed, 99 files
  → shape: mechanical   # pure deletion

merged, 0 comments, 8,000 lines, ~50% added / ~50% removed, 130 files
  → shape: mechanical   # reformat/codemod

merged, 0 comments, 600 lines added / 5 removed, 4 files
  → shape: unscrutinised_rubber_stamp   # addition-heavy, non-trivial — NOT mechanical
```

### 2f. Size metrics

Size band is classified by `lines_changed` (= lines_added + lines_removed).
`lines_added`, `lines_removed`, `lines_changed` all reported on every PR — each carries distinct signal.
Net change (added − removed) is derivable; not a first-class field.

**Size band ≠ complexity.** Shape label carries the complexity signal; size band is just size.
A `mechanical` PR can be `huge`; an `unscrutinised_rubber_stamp` can be `small`.

**Default bands (configurable — names and thresholds user-defined):**
| band    | lines_changed |
|---------|--------------|
| trivial | ≤ 50         |
| small   | ≤ 150        |
| medium  | ≤ 300        |
| large   | ≤ 600        |
| xl      | ≤ 1200       |
| huge    | > 1200       |

> These bands are the default; bands are config, so a team can set its own cuts.

Band label always emitted alongside raw `lines_changed` count — analyst can see proximity to boundaries directly.

```
# Size band with raw count
PR, lines_added=180, lines_removed=130 → lines_changed=310, band="large"
  → { lines_added: 180, lines_removed: 130, lines_changed: 310, size_band: "large" }
  # analyst sees 310 is just over the 300 medium/large boundary

# Mechanical detection uses composition, not just size
PR, lines_added=0, lines_removed=40000, 99 files → band="huge", shape="mechanical"
  # huge by size; not flagged as unscrutinised

PR, lines_added=600, lines_removed=580, 130 files → band="xl", shape="mechanical"
  # high churn but balanced add/remove → reformat/codemod, not flagged

PR, lines_added=600, lines_removed=5, 4 files → band="xl", shape="unscrutinised_rubber_stamp"
  # addition-heavy, non-trivial → flagged

# Custom bands
user configures: [{ name: "small", max: 100 }, { name: "medium", max: 300 }, { name: "large", max: null }]
PR with lines_changed=250 → size_band="medium"
PR with lines_changed=450 → size_band="large"
```

### 2g. Release cadence and age-per-stage

> The calendar-days fallback for the queue flag works without cadence; the cadence-relative
> windows (and the age-per-stage flags that depend on `_windows`, §2e) layer on top.

**Cadence detection** is a one-shot command (`retroscope cadence-detect` or equivalent), not part of every metrics run. Aggregation runs are over months of data, not weekly.

Detection heuristic: cluster `merged_at` timestamps; a merge window = 24h period starting at the first merge in a detected cluster. Supports weekly, sprint, quarterly, N-item batch — heuristic finds clustering, does not assume shape.

Output of cadence-detect:
- Detected windows with dates + confidence score
- If no clear pattern (organically distributed) → flag it; prompt user to configure explicitly or accept "no cadence"
- User confirms or overrides; result saved to config; subsequent metrics runs read from config

**Age-per-stage** (when cadence configured): each bucket reports release windows elapsed.
`queue_windows`, `active_review_windows`, `release_wait_windows`, `ttm_windows`.
Raw window count is the reported value — severity interpretation is the analyst's job, optionally aided by configurable thresholds.

**Severity thresholds** (optional, configurable): global defaults with per-stage override.
Default labels: 1 window = `missed`, 2 = `hanging`, 4 = `catastrophic`.
Emitted only when thresholds are configured; raw counts always emitted regardless.

```
# No cadence configured
PR, queue=5d, active_review=12d, release_wait=3d
  → { queue_days: 5, active_review_days: 12, release_wait_days: 3 }
  → no queue_windows / severity fields emitted

# Cadence configured (7-day cycle)
PR, queue=5d, active_review=12d, release_wait=3d
  → { queue_windows: 0.7, active_review_windows: 1.7, release_wait_windows: 0.4,
      ttm_windows: 2.9 }

# Severity labels (thresholds configured at defaults: 1/2/4)
queue_windows=1.2, active_review_windows=4.3, release_wait_windows=0.3
  → { queue_severity: "missed", active_review_severity: "catastrophic",
      release_wait_severity: null }  # below 1-window threshold

# Per-stage override example
config: { default_thresholds: [1,2,4], release_wait_thresholds: [2,4,8] }
release_wait_windows=3.1
  → release_wait_severity: "hanging"  # uses override; 3.1 >= 2 but < 4

# deferred_then_waved threshold
no-comment merged PR, ttm_windows >= 1 → shape: deferred_then_waved
  (ttm_windows reported; analyst reads severity from it)

# cadence-detect: clear weekly pattern
50 PRs, merges cluster on Mondays → detected_cadence: { type: "weekly", window_day: "Monday",
  window_duration_hours: 24, confidence: 0.87 }
  → prompt user to confirm

# cadence-detect: no pattern
50 PRs, merges spread uniformly across days → { pattern: "none_detected", confidence: 0.12 }
  → prompt user to configure explicitly
```

### 2h. Bot / system account identification

`is_bot: bool` on every account in the forge-neutral record. Default: `false` (human).

**Detection layers (in priority order):**
1. Forge-provided account type (`type: Bot` on GitHub; `type: app_user` on Bitbucket, §1i)
2. Name pattern matching — configurable; defaults: `[bot]` suffix, case-insensitive `bot` substring
3. User force-bot list — explicit accounts to mark as bot regardless of forge/pattern signal
4. User force-human list — explicit accounts to mark as human, overrides all of the above
5. Fallthrough → `is_bot: false`

**Stats layer:** bot accounts excluded from engagement metrics, comment counts, reviewer stats.
**Display layer:** top human reviewers reported separately from bot activity summary — never mixed.

```
# GitHub bot account
user { login: "claude[bot]", type: "Bot" }
  → is_bot: true  (forge type signal)

# Name-pattern match (no forge type available)
user { display_name: "dependabot", type: "User" }
  → is_bot: true  (pattern match on "bot" substring)

# Company automation account — looks like a user
user { display_name: "ci-pipeline-runner", type: "User" }
  → is_bot: false by default
  → is_bot: true if "ci-pipeline-runner" in user force-bot list

# Bot-looking name but real person
user { display_name: "Robotic Tim", type: "User" }
  → is_bot: true (naive pattern match on "bot" substring... but)
  → is_bot: false if "Robotic Tim" in user force-human list  (override wins)

# Forge type says Bot but user knows it's a human account
user { login: "deploy-bot-marais", type: "Bot" }
  → force-human list override → is_bot: false

# Bot excluded from reviewer stats
claude[bot] leaves 200 inline comments, approves PR
  → excluded from top-reviewer list
  → surfaced as separate bot-activity line: { account: "claude[bot]", comments: 200, approvals: 1 }

# Display: top reviewer list
5 PRs, human reviewers + claude[bot] with 10× the comment volume
  → top_reviewers: [R1, R2, R3, ...]  (humans only, anonymised)
  → bot_activity: [{ code: B1, comments: N, approvals: M }]
```

### 2i. Thread analysis

Threads reconstructed from `parent_id` linkage. A **thread** = root comment + all descendants.
A **turn** = contiguous block of comments from the same author within a thread.

**Tracked signals:**
- `inter_turn_gaps[]` — time between last comment in one turn and first in the next (deferral signal)
- `thread_depth` — max nesting depth per thread (4+ = contested; churn signal)
- `re_engagement_count` — reviewer returns to a thread after author has responded
- `author_context_comments` — root comments by PR author (context-setting / discussion primers)

**Exclusions from reviewer engagement metrics:**
- Bot comments (already flagged `is_bot`)
- Author replies to their own root comment
- `author_context_comments` (root comments by author) — tracked separately, not counted as reviewer engagement

```
# Basic thread reconstruction
comments: [
  { id: 1, parent_id: null, author: "Alice", ts: T1 },
  { id: 2, parent_id: 1,    author: "Bob",   ts: T2 },   # reply
  { id: 3, parent_id: 1,    author: "Alice", ts: T3 },   # author re-engages
]
→ thread: { root: 1, turns: [Alice@T1, Bob@T2, Alice@T3] }
→ inter_turn_gaps: [T2-T1, T3-T2]
→ thread_depth: 2 (root + 1 level of replies)
→ re_engagement_count: 0  (Alice responding is author, not reviewer re-engaging)

# Reviewer re-engagement
{ id: 4, parent_id: 1, author: "Bob", ts: T4 }  # Bob comes back after Alice's reply
→ re_engagement_count: 1

# Deep thread (churn signal)
thread with 5 levels of nested replies
→ thread_depth: 5  (flagged; threshold configurable, default: > 4)

# Author context-comment (root, primes discussion)
{ id: 10, parent_id: null, author: "Bob (PR author)", ts: T1,
  content: "I realize this is weird, I did it because X" }
→ author_context_comments: 1
→ NOT counted in non_author_comment total
→ thread tracked normally; if Alice replies, that reply counts as reviewer engagement

# Author context-comment with no reviewer response
PR author posts 3 root context-comments; 0 reviewer replies to any
→ author_context_comments: 3, non_author_comments: 0
→ shape: never_engaged  (0 reviewer comments)
→ BUT: author_context_comments > 0 noted — silence is on reviewer side, not author
→ display / MCP surfaces this distinction

# Comments arrive out of order (not chronological in list)
→ thread turns sorted by timestamp before gap computation
→ first_engagement = min(timestamp) where author ≠ pr.author and not is_bot

# Bot reply in thread — excluded from turn/gap analysis
{ id: 5, parent_id: 1, author: "ci-bot", is_bot: true }
→ not counted as a turn; inter_turn_gap skips over it
→ thread_depth still counts the nesting level (structural) but bot turns excluded from engagement

# Per-PR thread summary
→ { thread_count, max_thread_depth, mean_inter_turn_gap_hours,
    p90_inter_turn_gap_hours, re_engagement_count, author_context_comments }
```

---

## 3. Reviewer reaction-time / blocking

*(NEW — code-only until now, real-data-validated; a separate lens from §2a. §2a asks "how long
did this PR sit in each phase" — process. This asks "how fast does this reviewer react once armed"
— behaviour. The two never collapse into each other.)*

**Measurable-only principle.** Arming keys on **observable events**, never imputed ones. A slow
reviewer is reported, not explained; confounders (offline coordination, PTO, WIP commits) are the
reader's caveat carried on the artifact, not a claim the tool makes. This principle also governs §6.

**Arm / disarm.** Per (reviewer, PR), **at most one open window at a time**:
- a **commit arms** a *disengaged* reviewer (a commit is a public request for eyes)
- that reviewer's next **comment or approval disarms** them → window = arm→disarm = response time
- a later **significant push re-arms** → a new window. **Only a *significant* push** (the §2a
  threshold: cumulative ≥ `min(5% of PR lines, 50)`, excluding base-merges) re-arms — this is the
  same "new ask vs continuation" discriminator as stale-on-push and approval rounds.
- the only de-arm / re-arm events are **observable**: a significant push and a **re-ready from
  draft**. Nothing is imputed.

**Burst coalescing (do not manufacture micro-windows).** Re-arming on *any* push would over-count
windows in a live burst and flood the response median with near-0h micro-windows.

A live back-and-forth — many small pushes
and comments in one session — is **one** engagement, not N windows. Because only significant pushes
re-arm, sub-threshold pushes in a burst don't open new windows, and comments while disarmed are just
comments. A 2-hour flurry of 10 small pushes + 10 comments → **one** window (the real time-to-notice),
not ten near-0h ones flooding the median. A *significant* rework in that window would re-arm — because
it genuinely re-asks for review.

**Genuine-zero guard.** A `0.0h` window is admitted only when both endpoints are **present and truly
equal** (a real instant response). A *missing* endpoint never yields `0.0h` — it produces no duration
at all (→ `null` / `censored` / `data_quality`), so defaulted zeros are structurally impossible. See §1.

**Sacred rules (do not regress):**
- **Merge-commit timing rule:** no commit at or after the terminal timestamp can arm anyone. (Not
  merge-commit *detection* — a timing rule. Was ~800/868 unresolved windows.)
- **Draft:** a push while in draft doesn't arm; the re-ready does.
- **Bots excluded from arming** and from first-engagement (a CI bot commenting at PR creation must
  not read as instant first review — the old `0.0h` artifact).
- `available=false` when the PR has no commit timeline (refuse to fake blocking).

**Window close — where the hours go:**

| close_reason | when | routes to | in response median? |
|---|---|---|---|
| `resolved` | reviewer responded | response time | **yes — only this** |
| `censored` | PR open, no response, code in front of them now | `unresolved_rate` | no |
| `superseded` | PR merged with window open | `superseded_rate` | no |
| `declined` | PR abandoned with window open | `superseded_rate` (folded) | no |
| `stalled` | PR quiet (no commits *and* no comments from anyone) ≥ `stall_hours` | excluded entirely | no |

- **superseded checked before stalled:** a window that went quiet then merged is `superseded`
  (merged past them), not `stalled` — a silent run-up to a merge is not dead time, and the
  "concluded without you" event stays *visible* in `superseded_rate` rather than vanishing.
- **`stall_hours`** = config, default 48, measured in the **same clock as the response time** (if
  weekends excluded, 48 business-hours — a weekend alone must not trip "stalled").

**Output type P6 — the response window (promoted to public schema):**
```
{ reviewer, pr_id, blocked_from, blocked_to, hours,
  close_reason,                     # resolved|censored|superseded|declined|stalled
  resolved, censored, stalled, superseded,   # booleans, derivable from close_reason
  author_commits_in_window,         # counted on /commits (raw), not the full push set
  cold }                            # folded-in from P5: reviewer approved w/o ever commenting
```
The full P5 engagement row is NOT a separate type — its timing fields duplicate this window; only
`cold` (the per-(reviewer,PR) rubber-stamp signal, which PR-level counts erase) survives, as a flag.

**Rollup into `by_reviewer` (a ranked pack axis, tier-aware §"Output granularity"):**
`median_response_hours`, `p90_response_hours`, `unresolved_rate` (beside the median, never inside),
`superseded_rate`.

```
# Basic resolved window
commit T0, reviewer R comments T0+3h → { hours: 3, close_reason: resolved }

# Re-arm on push → two windows
commit T0, R comments T0+2h (resolved), R re-armed by push T0+5h, approves T0+6h
  → windows: [{hours:2, resolved}, {hours:1, resolved}]

# Merge-commit timing rule
commit lands 30s before merge (or at/after terminal) → arms nobody; no phantom "never came back"

# Draft push doesn't arm
PR in draft, push lands → no window opened; re-ready at T1, commit T2 arms R

# Superseded — merged past an open window
R armed T0, never responds, PR merged T0+40h via other approvals
  → { hours: 40, close_reason: superseded } → superseded_rate, excluded from median

# Superseded beats stalled — quiet then merged
R armed T0, PR silent 50h (> stall), then merged
  → superseded (NOT stalled) — stays visible

# Stalled — quiet and still open
R armed T0, PR silent 50h (no commits, no comments from anyone), still OPEN
  → { close_reason: stalled } → excluded entirely (dead time)

# Censored — open, recent, unanswered
R armed T0, still OPEN, 6h elapsed, no response
  → { hours: 6 (lower bound), censored } → unresolved_rate, not the median

# Cold reviewer (rubber-stamp signal)
R approves having never commented on the PR
  → window { cold: true } — surfaces even when PR-level comment count is high (A carried discussion)

# No commit timeline
PR record has no commits → available=false; no windows computed (not faked)
```

---

## 4. Author-response mirror

*(NEW — `compute_author_response_time`. The arm/disarm model pointed at the author. Deliberately
**asymmetric** with §3; do not "restore symmetry" — it would erase the dropped-ball case this exists
to surface.)*

**Arm / disarm (author side):**
- a reviewer **comment or `changes_requested` arms the author** — a bare **approval does not** (nothing
  to act on)
- the author's next **push or reply disarms** them
- **one availability timeline**, not per-thread: the author is armed by the *earliest unanswered*
  reviewer comment, disarmed by their next push/reply. (Per-thread is a later refinement.)
- **Burst:** the single timeline already dampens flurries (10 reviewer comments while the author is
  already armed open no new windows). The residual case — a reviewer re-commenting right after each
  author reply within one live session inflating window count — is a **small open refinement**: there
  is no "significant push" equivalent on the comment side to key coalescing on. Noted, not solved.

**The asymmetry (deliberate):**
- **No stall excuse.** On the reviewer side a quiet PR is dead time (excluded). On the author side,
  **dormant time stays IN the author's response time**, flagged `dormant_hours` — not excused. The
  author is the party everyone is waiting on; others going silent is expected, the author going
  silent is the dropped ball the metric exists to catch.
- **Draft time stays charged to the author** (§2c) — a re-draft is the author taking the work back,
  exactly the time this metric captures. (Reviewer clocks subtract draft; the author's does not.)
- **Weekends** *are* excluded from the author clock too (if configured) — nobody is working, so it's
  not time the author is sitting on anything. (This does not contradict the draft/dormant asymmetry:
  draft/dormant is the author holding the work; a weekend is the calendar, not the author.)

**Output (author-side of P6) + `by_author` rollup:**
```
{ available, timeline[]: { blocked_from, hours, resolved, dormant, close_reason } }
by_author: median_response_hours, p90_response_hours, unresolved_rate, dormant_hours   # ranked pack axis
```

```
# Basic author response
reviewer comments T0, author pushes fix T0+4h → { hours: 4, resolved }

# Dormant charged, not excused
reviewer comments T0, author silent 6d then replies → { hours: 144, dormant: true, dormant_hours: 144 }
  → stays IN median (asymmetric — a reviewer stall here would be excluded)

# Bare approval doesn't arm
reviewer approves with no comment → author not armed (nothing to respond to)

# Re-draft keeps charging the author
reviewer comments T0, author re-drafts T0+2h for rework, re-readies T0+50h, pushes T0+52h
  → author response includes the draft window (52h) — draft time charged to author, not excused

# Censored author window
reviewer comments T0, author hasn't responded, PR still OPEN, 8h elapsed
  → { hours: 8 (lower bound), close_reason: censored } → unresolved_rate, not the median
```

---

## 5. Cross-PR aggregation

```
# Distribution reporting (never bare mean)
any duration field across N PRs
  → { median, p90, mean, n, tail_dominance_flag (mean > 2×median) }

# Survival (Kaplan–Meier) — censored observations kept, not dropped or taken as final
any duration field across N PRs, some still running at snapshot (per-stat censorship:
an open PR's queue that already ended is complete; only a clock still running is censored)
  → survival[stat] = { median, p90, median_reached, p90_reached, n, n_censored,
                       method: "KAPLAN_MEIER" }
  → a quantile the curve never reaches → null + *_reached=false (unknown, not a guess)
e.g. 1h, 2h, 3h done + three still waiting at 10h
  → completed-only median 2h; survival median 3h; p90 not reached

# Approval coverage
10 merged PRs, 7 have at least one approval event, 3 do not
  → approval_coverage=0.70, approval_miss_count=3

# By-reviewer
reviewer stats reported as top human reviewers + separate bot-activity summary
  → bot accounts NOT mixed into top-reviewer list
  → "claude[bot] reviewed 1.9M chars" surfaced separately, not ranked #1

# Shape distribution
batch of 50 PRs
  → shape_distribution: { healthy_review: 20, churn: 5, deferral: 8, ... }

# Rejection and landing (§1h) — in summary, so every lens bucket carries them too
225 DECLINED: 149 closed by a bot, 76 by a person
  → summary.rejected_by = { person: 76, bot: 149 }   (+ unknown: n when closer not known)
219 merged, 150 with ≥1 maintainer push
  → summary.maintainer_push_rate = 150/219 (over merged PRs)
  → summary.push_history_lost_rate = share of all PRs with push_history_lost
  → summary.push_source = { runs: n, commits: n, none: n }
```

### 5a. Lenses — analysis-time grouping

*(Settled 2026-09-25.)* A **lens** is a named, config-defined function PR → **exactly one label**;
the aggregate is then broken down by that label (`by_lens`). "Kind of work" (fix / migration / new
module), target series, size are all lenses. Decisions:

- **Computed at analysis time, never stamped at ingest.** The raw cache and the forge-neutral record
  carry no lens labels; `compute_pr_metrics` applies the configured lenses. Changing a rule and
  re-running `analyse` re-labels the whole cohort offline — rules are expected to iterate (OCA
  title tags are inconsistent: `[16.0] [FIX]`, `[FIX]` with no series, `[RFC]`).
- **One label per PR per lens** — a partition, so the buckets of a lens sum to the cohort and no
  PR is double-counted. "Large *and* simple" is either one rule with two conditions (a composite
  label) or two lenses; crossing two lenses (a cross-tab) is deferred.
- **Rule inputs describe the work, never how review went.** Allowed: `title`, `target_branch`,
  `repo`, `size_band`, `author_is_bot`. Excluded: forge labels (on OCA mostly review state — `approved`,
  `ready to merge`, `merged 🎉` — so grouping by them leaks the outcome into the grouping), `shape`
  (review-derived, §2e), any latency. The exclusion is the reversible choice: the raw cache keeps
  labels, so admitting them later needs no refetch.

**Config.** A lens has exactly one of `rules` (ordered; first match wins; conditions within a rule
are ANDed; a rule with no conditions matches everything) or `value` (the label *is* that field's
value — `target_branch`, `repo` or `size_band`). Unmatched / missing value → `default` (default `"other"`). Regex conditions use search
semantics and are case-sensitive — anchor or add `(?i)` yourself. Config errors fail loudly at
load: unknown or excluded rule key, invalid regex, both or neither of `rules`/`value`.

```toml
[lenses.kind]
rules = [
  { label = "migration",   title = '\[MIG\]' },
  { label = "new_module",  title = '\[ADD\]' },
  { label = "big_fix",     title = '\[FIX\]', size_band = ["large", "xl", "huge"] },
  { label = "fix",         title = '\[FIX\]' },
  { label = "dependency",  author_is_bot = true },
]
default = "other"

[lenses.series]
value = "target_branch"
```

**Output.** Per PR: `lenses: { kind: "fix", series: "18.0" }` — every configured lens, one label
each. Aggregate: `by_lens[lens][label]` = the **tier-1 block** computed over that bucket's PRs
alone, identical to what `aggregate` would report for that subset: `summary` (`n_prs`, `n_merged`,
`approval_coverage`), `state_distribution`, `distributions`, `survival`, `censored_fraction`, and
its own `warnings` (§16 — `LOW_N` fires per bucket, which is the point: most buckets are small;
`SIZE_BAND_COLLAPSE` is dropped from a `size_band` lens's buckets, where it restates the grouping).
Buckets carry **no** `by_reviewer` / `by_author` / relational rows (a per-person view inside a
small bucket is close to identifying — §"Output granularity"). Only labels with ≥1 PR appear.
No lenses configured → `lenses: {}`, `by_lens: {}`.

```
# first match wins; conditions AND
"[18.0][FIX] x", 450 lines (large) → kind: big_fix
"[18.0][FIX] x", 20 lines (trivial) → kind: fix
"[16.0] [FIX] x"                    → kind: fix        (search, not prefix)
"Update README"                     → kind: other      (default)
"[MIG] x", target_branch 19.0       → series: "19.0"   (value lens)
no target_branch                    → series: "other"

# a partition
cohort of 58 → Σ by_lens.kind[*].summary.n_prs = 58

# excluded input
rules = [{ label = "done", labels = "approved" }]  → config error (labels are not a lens input)
```

*Deferred:* §8 manual override of a lens label; cross-tabs of two lenses; a CLI listing of which
titles fell to `default` (the rule-iteration loop). PR rows carry the label, not the title (§14
hygiene: titles can name customers).

---

## 6. Second-order / relational metrics

*(Per-observation, late-aggregated: none are derivable from a median-collapsed
aggregate ("a ratio of medians is not the median of ratios"). This subsystem is the architectural
reason the aggregate must retain per-PR / per-pair rows (§5 architecture).)*

**Tone governance (load-bearing here).** These are the most sensitive metrics — comparative between
named people by construction. Each is mapped to its **tightest output tier** (§"Output granularity")
and every one carries a hard **"association, not causation"** label. Confounders (offline
coordination, PTO, seniority, WIP) are the reader's caveat on the artifact, never a tool claim (§3
measurable-only principle).

| Metric | Definition | Tier |
|---|---|---|
| Author-share of service | per PR `min(1, author_h / service_h)`; pooled + median-over-fed-back-PRs + %-drawing-feedback | 1 aggregate / 2 self |
| Seeder/feeder balance | `reviewed − K·authored` (PRs and LOC); **K = mean reviewers/PR, data-derived, config override** | 1 aggregate / 2 self / **3 named** |
| Longitudinal trend | month-bucketed iteration latency: same-day rate, fast rate, p90 | 1 aggregate / 2 self |
| Head-to-head | both armed on same PR: faster disarm = win, slower = loss, within ε = draw, no-response = mute | **3 gated local-only** (aggregate "assignment balanced?" at 1) |
| Scrutiny ratio | leave-one-author-out: X's response/density on Y's PRs vs X's baseline excluding Y | **3 gated local-only** (team variance at 1) |

```
# Author-share of service (cap at 1)
PR: service_h=40, author held 30h of it → author_share = min(1, 30/40) = 0.75
PR: service_h=40, author held 55h (odd data) → author_share = min(1, 55/40) = 1.0 (capped)
aggregate → { pooled: Σauthor_h/Σservice_h, median_share_over_fed_back_prs, pct_prs_drawing_feedback }

# Seeder/feeder balance (K data-derived)
cohort mean reviewers/PR = 1.8 → K = 1.8
person: reviewed 40 PRs, authored 30 → balance = 40 − 1.8·30 = −14  (under-reciprocating)
  → tier-1: distribution of balances (is the team lopsided). tier-3: the named ranking.

# Head-to-head (assignment-controlled, tier-3)
PR#12: R1 armed T0 disarms +2h, R2 armed T0 disarms +9h → R1 win, R2 loss
PR#13: both disarm within ε=1h of each other → draw
PR#14: R1 responds, R2 never does (superseded) → R1 win, R2 mute
  → only over PRs BOTH saw (controls for who-got-assigned-what); tier-3 gated

# Scrutiny ratio (leave-one-out, tier-3)
X median response on Y's PRs = 18h; X baseline excluding Y = 6h → ratio 3.0 (Y's PRs sit longer w/ X)
  → surfaces the anomaly; does NOT explain it (offline comms? friction? noise?) — reader's call

# Longitudinal (tier-1)
reviewer iteration latency by month → { 2026-05: {same_day_rate: .4, fast_rate: .7, p90_h: 52}, ... }
  → the temporal axis the snapshot-timestamp work (§1f) converges on
```

---

## 7. Output / display

```
# Method metadata on stats
size↔latency correlation output
  → { "value": -0.23, "method": "SPEARMAN", "n": 47 }

# Anonymisation
per-PR output with reviewer names
  → reviewer names → stable opaque codes (e.g. R1, R2); same code = same person across PRs in batch
  → de-anonymised mode: opt-in flag

# Misinference flagging (post-processing pass — TBD)
single-field stats that are commonly misread
  → flags emitted alongside numbers (e.g. "mean>>median: tail-heavy distribution, mean may mislead")
```

### 7a. Static HTML report — `retroscope render`

*(Added 2026-09-26.)* `retroscope render RUN` turns a saved run (a run directory, or a
bare `aggregate.json`) into one static HTML page: `report.html` in the run directory,
or `--out`. A report to read and pass on, not a dashboard — no filters, no live data.

- **Tier 1 by construction.** It reads only the team-aggregate blocks: `summary`,
  `state_distribution`, `survival` / `distributions` / `censored_fraction`,
  `by_lens`, `shape_distribution`, `size_band_distribution`, `correlations`,
  `longitudinal`, `warnings`. It never reads `by_reviewer`, `by_author`,
  `bot_engagement`, `prs`, `seeder_feeder`, `head_to_head` or `scrutiny` — so a
  `--named` run renders exactly like a coded one, and no identity reaches the page.
- **Self-contained.** One file, inline CSS and SVG, no scripts, no fetches — opens
  offline, attaches to an email, and leaks nothing when opened. Follows the OS
  light/dark preference.
- **Every value is escaped.** Lens labels come from forge data (a branch name) and
  config; they are text, never markup.
- **Durations read from the censoring-aware estimate** (`survival`, Kaplan–Meier):
  median and p90, or "not reached" when the estimate never gets there — never a
  number standing in for it. Plotted on one shared log time axis (an hour to a year)
  across every chart, so charts compare by eye.
- **Rejected, split by who closed it** (§1h): the cohort shows "Rejected" with its
  person / bot split, and — when known — the share of merged PRs landed with maintainer
  pushes and of PRs whose push history was lost to a rewrite.
- **A share never rounds to none or all:** a whole percent, except "<1%" for a few
  and ">99%" for nearly all — 0% and 100% mean exactly that.
- **Small groups are marked, not hidden.** A lens bucket with `LOW_N` is shown faded
  and labelled "n<10"; its numbers stay in the table.
- **Lens buckets are ordered by size (n), never by a latency** — a breakdown by repo
  or kind is context, not a league table.
- **Size bands are defined where they appear.** The proxy is lines added + removed over
  the whole diff (every file, translations and generated files included); the page
  spells out the full scale beside the size-band chart and any `size_band` lens, and
  each band row carries its own line range. Thresholds come from the run's manifest
  config (`size_bands`), else the §2f defaults — never hard-coded in the page.
- **Provenance in the header**, from the manifest when present: label, repos, created
  window, snapshot span, identities (coded / named), retroscope commit.

```
retroscope render ~/.retroscope/runs/pooled/20260926T013439Z-q2-2026-4repos
  → .../20260926T013439Z-q2-2026-4repos/report.html

by_lens.kind.fix: survival.queue_hours {median: 16h, p90: null, p90_reached: false}
  → "16h" and "p90 not reached"; the range line runs to the axis edge, open-ended

by_lens.series["<b>18.0</b>"]  (a hostile branch name)
  → rendered as the text &lt;b&gt;18.0&lt;/b&gt;
```

**Deferred:** a tier-2 "self vs team" page; kind × repo cross-tabs (needs the
aggregate to carry them first); run-to-run comparison.

### 7b. Slices — one cohort, narrowed

*(Added 2026-09-27.)* A **slice** narrows an analysed cohort to the PRs matching every
given filter and aggregates them as a cohort of those PRs alone. It is the core of the
local viewer (`retroscope serve`, next): the viewer computes per-PR metrics once, then
each view is a slice → aggregate → the §7a page.

- **Filters, all optional, ANDed:** `repos` (exact `owner/repo`), `created` (FROM, TO)
  — inclusive, on the PR's created date, the same membership key as `--created` (§1f) —
  and `lenses` ({lens: label}, e.g. `author = human`). No filters = the whole cohort.
- **Slicing adds no meaning.** A slice's aggregate equals analysing that sub-cohort
  (`analyse REPO --created FROM..TO`), and a one-lens slice's tier-1 blocks equal that
  lens's `by_lens` bucket (§5a). Nothing is re-weighted, re-labelled or re-censored:
  each PR keeps the clocks of its own snapshot.
- **Per-PR metrics carry `created_on`** (the created date, `YYYY-MM-DD`) so a date window
  applies after analysis; `month` stays as the longitudinal key.
- **Small slices are marked, not refused.** A slice of a few PRs carries the usual
  `LOW_N` warnings; the viewer offers week and month windows rather than single days.
- **Aggregate-first.** A slice's output is the cohort aggregate; the viewer shows the
  tier-1 page (§7a) and no per-PR rows.

```
slice(prs, repos=["django/django"], created=("2026-05-01", "2026-05-31"),
      lenses={"author": "human"})
  → django's human-authored PRs created in May; aggregate(...) over them
```

### 7c. Local viewer — `retroscope serve`

*(Added 2026-09-27.)* `retroscope serve RUN` serves a saved run's cohort as a live,
sliceable §7a page. The cohort and config come from the run's manifest; the PRs are
re-read from the local raw cache and their metrics computed once at startup. Each view
is a §7b slice → aggregate → the §7a page, with a filter form above it.

- **Filters are GET query parameters:** `repo` (repeatable), `from` / `to` (created dates,
  either may be left open), `month` (`YYYY-MM`, instead of `from` / `to`), and
  `lens.<name>=<label>`. An unknown repo, lens or label, a malformed date, or `month`
  with `from` / `to` is a 400 page naming the problem — never a silently empty view.
- **The page stays §7a's page:** a plain HTML form, no scripts, every value escaped.
- **The form's lens counts are within the current slice**, each ignoring its own lens's
  pick, so the other labels stay useful; labels keep their run-wide order by size (a
  size lens: band order, smallest first). A lens valued by `repo` is left off the form
  (the repo boxes are that choice) but still filters by URL.
- **Aggregate-only.** Views are built from tier-1 blocks; there is no per-PR or
  per-person view and no JSON endpoint. The raw cache (real logins) stays in the
  process; only pages leave it.
- **The header names the slice** (its filters) and the snapshot span of the PRs actually
  loaded — the cache may have moved on since the run was saved (an open PR refetched),
  so the view says what it is over rather than borrowing the run's span.
- **Localhost by default** (`--host 127.0.0.1 --port 8471`).
- **Views are cached in memory**, keyed by their filters: a view costs one aggregate
  (seconds on ~1.6k PRs), so a repeat is instant.

```
retroscope serve ~/.retroscope/runs/pooled/20260927T133137Z-q2-2026-cross-project
  → http://127.0.0.1:8471/?repo=django/django&month=2026-05&lens.author=human
```

### 7d. Trend by created week — same horizon for every period

*(Added 2026-09-27.)* The viewer's page carries a trend: the slice's PRs bucketed by
the week (Monday start) or month they were created, with each bucket's Kaplan–Meier
median for first comment, first approval and open → merge.

- **One horizon for every period.** A recent period has had less time to finish, so its
  plain median is biased fast (only the quick PRs are done) or not reached. Each clock
  is therefore cut at the same horizon H after it starts (default 30 days; 7 and 90
  offered): a duration past H counts as "still running at H" (censored at H). A median
  is then either within H or "not within H" — never a number past H.
- **A period too young for H is marked incomplete**, not dropped: when its last day plus
  H is after the earliest snapshot in the loaded cohort, its PRs may not have had H yet.
- **A period the created window cuts is marked partial**: when the cohort's created
  window, narrowed by the slice's (§7b), starts after the period's first day or ends
  before its last, the period holds only some of its PRs — its n is not comparable to
  a whole period's. It is kept, and marked.
- **n < 10 is marked low**, as for lens buckets (§7a); empty periods between the first
  and last are shown as empty, so gaps read as gaps.
- **Membership is the slice** (§7b); the trend never re-labels or re-weights. It reads
  per-PR durations and their per-stat censoring only.
- `period=week|month`, `horizon=7|30|90` are viewer query parameters (§7c).

```
created week of 2026-09-21, horizon 30d, earliest snapshot 2026-09-27
  → incomplete (2026-09-27 + 30d not yet reached)
created window 2026-04-01 → 2026-06-30: week of 2026-03-30 (Mon) → partial;
  week of 2026-06-29 → partial; month 2026-04 → whole
open → merge: 2h (merged), 12d (still open), 40d (merged), 50d (merged); horizon 30d
  → (2h, done) (12d, running) (30d, running) (30d, running) → median not within 30d
    (the plain median would read 40d on the merged ones — past the horizon, never shown)
```

---

## 8. Manual overrides

Primary correction path: fix config (bot detection rules, size bands, cadence) and re-run.
Secondary path: per-PR field overrides for cases config cannot fix.

**Override store:** `manual_overrides: { pr_id: { field: value, ... } }` — stored separately from computed data. Any field can be overridden; no consistency guarantees if you set conflicting values.

Batch overrides: apply same override dict to a list of PR IDs (or a filter expression).

**Output flagging:** overridden fields stay plain scalars; `manual_fields: [...]` on the PR record lists which fields were touched. All fields always the same type — no union types. Downstream consumers check `manual_fields` to decide whether to trust or flag.

Rationale: manual overrides should be rare and light. If you're overriding many fields or the same fields repeatedly, fix the config instead.

```
# Shape override — classifier got it wrong
pr "feat-123", computed shape: "churn"
manual_overrides: { "feat-123": { shape: "deferral" } }
  → output: { shape: "deferral", manual_fields: ["shape"], ... }
  → MCP / display: sees manual_fields, flags for closer inspection

# Bucket correction — bot detection was wrong, first real comment was later
pr "feat-456", first_engagement_at: T1 (bot comment), real first engagement: T2
  → preferred fix: update bot detection config and re-run
  → fallback: manual_overrides: { "feat-456": { first_engagement_at: T2 } }
  → output: { first_engagement_at: T2, active_review_days: X,
              manual_fields: ["first_engagement_at", "active_review_days"] }
  # derived fields that change as a result are also listed in manual_fields

# Batch override — all PRs in a range mis-classified
manual_overrides batch: { pr_ids: ["feat-100".."feat-120"], fields: { shape: "mechanical" } }
  → each PR: { shape: "mechanical", manual_fields: ["shape"] }

# No guarantee on weird overrides
manual_overrides: { "feat-789": { queue_days: -5 } }
  → accepted; output may be nonsensical; manual_fields: ["queue_days"] still emitted
```

---

## 9. Structural principles

**All process boundaries emit structured data (JSON/YAML).** Operational output (progress, logs, warnings) → stderr only. Data → stdout or output file. This applies to: CLI data output, MCP responses, inter-layer contracts, file persistence.

**Internal layers are stateless.** Functions take explicit inputs, return explicit outputs. No hidden mutable state. Makes the system testable, pipeable, and MCP-serveable without surprises.

**Human-readable rendering is a display layer concern.** CLI intended for human use may produce plain text, colours, and unstructured progress output — but only at the terminal display layer, not in the computation or data layers underneath.

**MCP surface consumes the same structured output as the CLI data layer** — no special MCP serialisation. If the metrics JSON is well-structured, MCP gets it as-is.

```
# Correct: data on stdout, operational on stderr
$ retroscope metrics --repo foo 2>progress.log | jq '.aggregate'

# Correct: MCP tool call returns same JSON as CLI
mcp.get_metrics(repo="foo") → { aggregate: {...}, prs: [...], warnings: [...] }

# Wrong: mixing human text into stdout data stream
stdout: "Fetching 47 PRs... done!\n{ ... json ... }"  ← operational noise in data stream
```

---

## 10. Strip command

Forge-agnostic; operates on the forge-neutral record. Extensible config for strip profiles.

**Blind-review profile (default for agent consumption):**
- Keep: PR description, PR-level comments, inline comments with file path + line anchor
- Strip: metadata identifying fields, approval events, timestamps, diffstat details
- Author names: **kept by default** — contextual value ("Alice said this" lets analyst ad-hoc upweight by seniority); `--strip-authors` flag for true blind review

Strip profiles: named presets (blind-review, agent-consumption, summary) with per-field override. Presets are defaults; any field can be overridden on top of a preset.

```
# Blind review — names kept
strip(record, profile="blind_review")
  → { description: "...",
      comments: [{ content: "...", author: "Alice", is_inline: true, path: "foo.py" }, ...] }
  # author kept; approval/timing/diffstat stripped

# True blind — names also stripped
strip(record, profile="blind_review", strip_authors=true)
  → { description: "...",
      comments: [{ content: "...", is_inline: true, path: "foo.py" }, ...] }

# Custom profile
strip(record, profile={ keep: ["description", "comments.content", "comments.path"] })
  → only those fields in output

# Bot comments stripped in all profiles
comment where is_bot=true → excluded from strip output regardless of profile
```

---

## 11. Batch command

Fetch + metrics across multiple PRs. Data persisted per-PR as processed.

**Partial failure model:** each PR is fetched and saved independently. On failure, the record for that PR is absent; a retry reruns only failed PRs, not the full batch. No full-rerun required.

```
# Partial failure
batch of 50 PRs, PR #23 fetch fails (network timeout)
  → 49 records saved, 1 absent
  → batch output: { completed: 49, failed: [23], records: [...49 records...] }
  → retry: retroscope batch --retry-failed → fetches only PR #23

# Idempotent per-PR
PR #10 already fetched and saved
  → re-fetch skipped unless --force-refresh
  → existing record used in aggregation

# Mixed states in batch
batch includes OPEN + MERGED + DECLINED PRs
  → all included (whole-population default)
  → censored fields flagged per-PR as normal
```

---

## 12. Mode A — deep single-PR fetch (`get`)

Returns the full forge-neutral record + forge-specific enrichment. No strip applied — strip is a separate explicit step.

```sh
retroscope get myrepo 123 > pr-123.json
retroscope strip pr-123.json --profile blind-review > pr-123-stripped.json
# or piped:
retroscope get myrepo 123 | retroscope strip --profile blind-review
```

**Failure escalation is at the consumer level, not the fetch level:**
- `get`: exits zero if metadata succeeds; missing resources → `fetch_errors` dict + warning to stderr
- `--require <resources>`: makes warning prominent; does NOT change exit behavior
- `strip`: permissive — passes through what's present, skips missing fields; exit zero
- `metrics` / analytics: hard failure if fields needed for computation are absent

```
# PR not found
retroscope get myrepo 999
  → stderr: "PR 999 not found in myrepo"; exit non-zero; nothing written

# Core resource failure (metadata succeeds, comments times out)
retroscope get myrepo 123
  → partial record with metadata + activity + diffstat
  → fetch_errors: { comments: "timeout" }; warning to stderr; exit zero

# --require makes warning prominent but doesn't fail the get
retroscope get myrepo 123 --require comments
  (comments fail)
  → stderr: "WARNING: required resource 'comments' missing (fetch_errors: {comments: timeout})"
  → partial record to stdout; exit zero

# strip on partial record — permissive
retroscope strip pr-123.json --profile blind-review
  (comments absent in record)
  → output contains what's present; no comments section; exit zero

# metrics on partial record — hard failure
retroscope metrics pr-123.json
  (comments absent, needed for shape/engagement)
  → stderr: "ERROR: cannot compute metrics — 'comments' missing"
  → exit non-zero, nothing written

# Attachment fetch failure — non-fatal, per-attachment
retroscope get myrepo 123 --fetch-attachments
  (ScreenX.png returns 403)
  → { filename: "ScreenX.png", url: "...", content: null, fetch_error: "403 Forbidden" }
  → rest of record intact; exit zero

# Inline comment anchoring — GitHub (diff-relative in enrichment block)
comment on auth.py, GitHub PR
  forge_neutral: { path: "auth.py", is_inline: true, content: "nit: rename this" }
  github:        { diff_position: 13, commit_id: "abc123" }

# Inline comment anchoring — Bitbucket (old-file / new-file line in enrichment block, §1i)
  forge_neutral: { path: "auth.py", is_inline: true, content: "nit: rename this" }
  bitbucket:     { from_line: 45, to_line: 49 }

# PR-level comment (no anchor)
  forge_neutral: { path: null, is_inline: false, content: "overall LGTM" }
  # no forge enrichment block
```

`--require` configurable in project config to avoid repeating on every call.

### 12a. `since`: events at or after T (contract only; built with its first consumer)

A fetch can be narrowed to one PR's events at or after an instant T. It serves
event-level views that ask "what happened since Tuesday" (review bunching by weekday,
the tier-2 self view), where refetching every PR's whole history is the cost. It is a
transport contract, the same on every forge; nothing below is built until a consumer
needs it.

**Contract:**
- **Input:** T is a timezone-aware instant. A naive or unparseable T is refused before
  any request.
- **Metadata stays whole.** The PR object (author, state, reviewers, created time) is
  fetched in full; only event lists are narrowed.
- **Event lists keep rows dated at or after T**, compared as instants. A row dated
  exactly T is kept. Every dated list is narrowed: activity, commits, comments, and
  forge timelines alike.
- **Undated rows are kept.** A row the forge gives no date is never dropped, since
  dropping it could lose an event inside the window.
- **Diffstat is whole or absent.** It is a state, not an event list; a `since` fetch
  may skip it, and says so in `fetch_errors` like any missing resource (§12).
- **The result is marked partial**: the envelope carries `since: T`. Nothing reads a
  narrowed payload as the PR's whole history.
- **Never saved as a PR's record.** The raw cache (§11) treats a settled PR's file as
  its whole history and reuses it without refetching, so it refuses a narrowed payload:
  saved there, it would silently feed a gap to every later run. A settled PR's cached
  whole payload may answer a `since` request by filtering it, and a consumer may fetch
  a settled PR whole (and cache it) instead of narrowed; an open PR is fetched, as in
  any run.
- **Never fed to per-PR metrics.** Latency buckets, rounds, shapes and windows (§2-§4)
  need the whole history; computing them from a narrowed record is a hard failure, as
  for a record missing `comments` (§12). Consumers count events; they don't time PRs.
- **PR selection is not part of the contract.** Which PRs to ask about (updated since
  T, a named list) is the consumer's choice.

**Equivalence is the test of every implementation:** for any T, a `since` fetch equals
the whole fetch filtered by the rules above. A forge may fetch less to get there:
- **Bitbucket:** `/activity` and `/commits` have been observed newest-first, so paging
  can stop at the first page whose oldest dated row is before T (that page is still
  filtered). The early stop is allowed only while equivalence holds on recorded
  payloads; the forge does not document the order.
- **Elsewhere**, or for any list without a known order: fetch whole, then filter.

```
# narrowed to the window, metadata whole
since 2026-11-03T00:00:00Z, PR with activity rows dated 11-04, 11-03T11:01, 11-02
  -> metadata in full; activity [11-04, 11-03T11:01]; envelope since: "2026-11-03T00:00:00Z"

# boundary row kept
row dated exactly 2026-11-03T00:00:00Z  -> kept

# instants, not wall clock
since 2026-11-03T00:00:00+02:00; row dated 2026-11-02T23:00:00Z  -> kept (= 01:00 +02:00)

# undated row kept
commit row with no date  -> kept

# naive T refused
since 2026-11-03T00:00:00  -> error "since needs a timezone"; nothing fetched

# never saved as a PR's record
since fetch of a closed PR  -> returned, not written to the raw cache;
  the next whole fetch is a normal fetch

# cache answers by filtering
closed PR already cached whole; since T  -> no request; cached payload filtered, marked since: T

# metrics refuse
compute metrics on a since-marked record  -> error "record narrowed to since T; per-PR
  metrics need the whole history"; nothing written

# Bitbucket early stop matches fetch-then-filter
activity pages [11-04, 11-03], [11-02, 10-28], [10-21, ...]; since 2026-11-03T00:00:00Z
  -> pages 1-2 requested, page 3 not; result equals the whole fetch filtered
```

### 12b. Forge credentials file

A fetching `run` finds its token in, first to last: `--token`, the environment
(`GITHUB_TOKEN`; `BITBUCKET_TOKEN` with `BITBUCKET_EMAIL`), then
`$RETROSCOPE_HOME/credentials.toml` (default `~/.retroscope/credentials.toml`). The file
fills only what the environment leaves unset, for this run only.

```toml
[github]
token = "github_pat_..."      # read-only public access is enough

[bitbucket]
token = "..."
email = "you@example.com"     # optional: makes the token an API token (Basic auth)
```

```
no --token, no GITHUB_TOKEN; file has [github] token
  -> run authenticates with the file's token

GITHUB_TOKEN set and file has [github] token
  -> the environment's token                    # the file fills gaps only

--token given
  -> the file is not read                       # one token per run, from the flag

file has [bitbucket] token and email, nothing in the environment; --forge bitbucket
  -> Basic email:token, as BITBUCKET_TOKEN + BITBUCKET_EMAIL would give

no file
  -> unauthenticated, as before

file readable or writable by group or others
  -> refused before any request, exit 2: "<path> is open to other users; chmod 600 <path>"

file not valid TOML, an unknown section or key, or a value that is not a string
  -> refused before any request, exit 2, one line naming the file and the key

after the run
  -> the process environment is as it was       # nothing leaks to later code

analyse, render, serve
  -> never read the file                        # they make no requests

the token
  -> never written to output, manifest or the raw cache
```

## 13. PR discovery (`find`)

Locates PRs across repos associated with a ticket slug via branch naming convention.
Finder-strategy extension point named for future (alternative discovery mechanisms: PR title match, commit message match) but not implemented.

```
# Basic find
retroscope find feat-102
  → scans configured repos for branches matching "feat-102" convention
  → returns: [{ repo: "foo", pr_id: 12 }, { repo: "bar", pr_id: 34 }]

# No matches
retroscope find feat-999
  → returns: []  (not an error)

# Multiple repos, one match each
  → results across repos unordered unless --sort specified
```

---

## 14. Anonymisation

Opaque reviewer/author codes (R1, R2, B1...) generated per-batch run.
Stable within a run; NOT stable across runs (cross-run stability would enable trivial re-identification by correlation).

De-anonymised mode: opt-in flag. Mode A (deep fetch / agent consumption) defaults to named (contextually useful); Mode B (metrics) defaults to anonymised.

```
# Same reviewer in two PRs within one batch run
reviewer "Alice" appears in PR #10 and PR #23
  → R1 in both (stable within batch)

# Across two batch runs
run 1: Alice → R1
run 2: Alice → R3  (codes reassigned; not guaranteed stable)

# Bot codes separate namespace
bot accounts → B1, B2... (not mixed into R1, R2... namespace)
```

### 14a. Where the projection is applied — the cohort output boundary

*(Added 2026-09-26.)* The cohort commands (`run`, `analyse`) project the aggregate
**after** computation, at the process boundary — the JSON printed, written by `--out`,
or saved under `runs/`. Computation, the raw cache and the lens labels never see codes.
Opt out with `--named` (local-only, and only with `--tier 3`, §14b); the manifest records which
under `options.identities` (`"coded"` | `"named"`). Consumer A (`get`, `strip`) is
unchanged: named.

- **Every identity-bearing field** is projected: `by_reviewer[].id`, `by_author[].id`,
  `bot_engagement[].id`, `prs[].author`, `prs[].reviewer_windows[].reviewer`, the keys
  of `prs[].bot_comment_counts`, `seeder_feeder[].person`, `head_to_head[].a/.b`,
  `scrutiny[].reviewer/.target_author`. One person → one code across all of them (R3
  in `by_reviewer` is R3 in `scrutiny`). A human who both authors and reviews is one
  R-code.
- **The numbering carries no information.** Codes are numbered in a per-run random
  order (a fresh random salt, never saved), not first-seen, alphabetical or ranked —
  so R1 is not "the busiest reviewer" nor "the first PR's author". Lists keyed by a
  person are re-ordered by code, so row order doesn't leak the sort they had.
- **Not projected:** repo, PR ids, lens labels, stats. People are what's protected,
  not PRs; on public forges a PR id re-identifies its author in one click — the
  projection is hygiene (§"Anonymisation is subsumed"), not anonymity.

```
# coded by default (the per-person blocks need --tier 3, §14b)
retroscope analyse OCA/sale-workflow --tier 3
  → by_reviewer: [{id: "R1", ...}, {id: "R2", ...}]; scrutiny: [{reviewer: "R2", target_author: "R7"}]
  → manifest options.identities: "coded"

# the same person across fields
"alice" reviews PR 10 and authors PR 11
  → by_reviewer R4, by_author R4, prs[PR 11].author R4, prs[PR 10].reviewer_windows[].reviewer R4

# opt out
retroscope analyse OCA/sale-workflow --tier 3 --named
  → logins as fetched; options.identities: "named"
```

**Deferred:** `--with-titles` (PR titles in `prs[]` for drill-down); a local de-anon key
("who is R4 in this run") — `analyse --tier 3 --named` over the same cache answers it today.

### 14b. Tier gating at the cohort output boundary

*(Added 2026-11-04.)* The cohort commands (`run`, `analyse`) emit only the blocks of
the requested tier (§"Output granularity"), at the same boundary as §14a: stdout,
`--out` and `--save` alike. Computation is unchanged; the gate is on what leaves.

- **Tier 1 (default):** team-level blocks only: `period`, `state_distribution`,
  `summary`, `distributions`, `survival`, `censored_fraction`, `shape_distribution`,
  `size_band_distribution`, `approval_coverage`, `approval_miss_count`,
  `bot_comment_fraction`, `cadence_configured`, `correlations`, `warnings`,
  `author_share`, `longitudinal`, `by_lens`, and `bot_engagement` (bot accounts,
  B-coded, not people).
- **Tier 3 (`--tier 3`):** adds the per-person and per-PR blocks: `by_reviewer`,
  `by_author`, `seeder_feeder`, `head_to_head`, `scrutiny`, `prs`. Still coded
  (§14a) unless `--named` is also given.
- **Every field has a tier.** A new `AggregateMetrics` field must be classified;
  an unclassified one fails the tests rather than leaking or vanishing quietly.
- Left-out blocks are **absent**, not empty: an empty list would read as "nobody".
- The manifest records `options.tier`. `render` and `serve` already read tier-1
  blocks only (`serve` rebuilds from the raw cache), so they work on either.
- **Tier 2 (self vs team) is not built:** `--tier 2` is refused with a message
  saying so.
- **Codes and tiers are separate axes.** Codes are hygiene; protection is the tier.
  `--named` without `--tier 3` is refused: names are only meaningful on per-person
  blocks.

```
# default — tier 1
retroscope analyse OCA/sale-workflow
  → summary, distributions, by_lens, ...; no by_reviewer / prs / scrutiny keys
  → manifest options.tier: 1, options.identities: "coded"

# per-person blocks, coded
retroscope analyse OCA/sale-workflow --tier 3
  → + by_reviewer [{id: "R1"...}], by_author, seeder_feeder, head_to_head, scrutiny, prs
  → options.tier: 3

# names
retroscope analyse OCA/sale-workflow --tier 3 --named
  → tier-3 blocks with logins; options.identities: "named"

# refused (exit 2, nothing fetched or written)
retroscope analyse OCA/sale-workflow --named      → "--named needs --tier 3"
retroscope analyse OCA/sale-workflow --tier 2     → "tier 2 (self vs team) is not built yet"
retroscope analyse OCA/sale-workflow --tier 4     → argparse choice error

# the --out note counts PRs from the summary, not prs[]
retroscope analyse OCA/sale-workflow --out x.json
  → "wrote x.json (24 PRs aggregated)"
```

---

## 15. Time units

- All durations stored and computed in seconds (precise internal representation)
- Default display: **days** (with hours always available in raw output)
- Business days: **opt-in**, requires timezone + locale config; available once cadence is configured

```
PR, queue=2h
  → { queue_hours: 2.0, queue_days: 0.08 }   # both always present

PR, active_review=13d, business_days configured (5d/week, UTC+2)
  → { active_review_days: 13, active_review_business_days: 9 }

# Without business_days config
  → active_review_business_days field absent (not emitted as null)
```

---

## 16. Misinference flags

Fixed set, extensible. Emitted as `warnings[]` on aggregate output.
Each warning: `{ code, stat, message, check: [field, ...] }`.

Default flags:
- `TAIL_HEAVY` — mean > 2× median on any duration stat → "tail-heavy; mean overstates typical; check median + p90"
- `LOW_N` — N < 10 on any stat → "small sample; distribution unreliable"
- `HIGH_CENSORED` — > 30% of a duration stat's observations are censored (clock still running at snapshot) → "lower bound only; read survival[stat]"
- `LOW_APPROVAL_COVERAGE` — < 70% of merged PRs have an approval → "approval stats exclude significant fraction of PRs"
- `BOT_DOMINATES` — bot comments > 50% of total → "engagement stats may be inflated; check bot-activity summary"
- `SIZE_BAND_COLLAPSE` — all PRs in one size band → "size-binned medians uninformative; all PRs same band"
- `NO_CADENCE` — release_wait reported but no cadence configured → "release_wait in calendar days only; cycles_elapsed unavailable"

User-defined rules follow same `{ code, condition, message, check }` shape.

---

## 17. Review bunching (cadence-adjacent)

Does review engagement pile up on particular weekdays, and before a release day?
Purpose: a report people read as a reason to investigate further. It is not a
judgment of anyone; no output ranks or names reviewers as better or worse.

No warnings in the MVP. Everything is surfaced as report content, laid out to be
salient. If warnings come later, they flag stuck states (for example review requests
on someone's name with no action for more than 3 days, board item
`stale-review-requests`), never an unusual amount or volume of activity.

Settled (board item `review-bunching-metric`):
- Content-blind: reads counts, timestamps and character lengths, never what a
  comment says. A content-aware classifier (keyword or LLM) is a later option, not MVP.
- MVP measures (a starting set, extensible):
  - share of reviewer comments and approvals by weekday
  - weekday of each PR's first reviewer engagement
  - the author's own comments by weekday, as the control
- Content-free effort signals in the MVP, because raw counts can't tell a skim from a
  detailed debugging thread: comment character length, thread depth, author pushes
  after a review round, and whether a burst sits on one PR or spreads across many.
- Reference data: rust-lang/rust-analyzer (Monday releases) and astral-sh/ruff
  (Thursday releases), as a pair.

### 17a. Comment length

Length is the comment's whole body in characters, quoted text and code blocks
included: pasting a chunk instead of linking to it is a choice, so it carries weight.
Each comment gets a neutral band label; the thresholds are config, defaults 50 and 5000.

```
comment body of 12 chars ("LGTM, thanks")
  → length 12, band "sparse"                  # < 50

comment body of 800 chars
  → length 800, band "standard"               # 50 <= length <= 5000

comment of 300 chars of prose + a 4000-char pasted stack trace
  → length 4300, band "standard"              # code block counts

reply quoting 2000 chars of the previous comment, plus 40 chars of its own
  → length 2040, band "standard"              # quote counts too

comment body of 6200 chars
  → length 6200, band "verbose"               # > 5000

config bands: {sparse_below: 100, verbose_above: 2000}, comment of 1500 chars
  → band "standard"                           # thresholds are config

report, per weekday
  → { comments, length_median, length_q1, length_q3,
      bands: {sparse: share, standard: share, verbose: share} }
                                              # shares, never a per-person score
```

Band names are descriptive, never "good"/"bad"/"lazy"; "standard" is the middle
band, not a target.

### 17b. Release day

The weekday trends are the core output and need no release day. A release day is an
optional overlay, from config only in the MVP; it is never inferred from merge or
review activity (that would be circular). Reading forge releases/tags is a later
option (it needs per-forge shapes, a rule for prereleases and nightlies, and slip
handling).

```
no release_day configured
  → weekday trends only; no release-relative view; release_day_source: none
                                              # not an error, not a warning

config release_day: thursday
  → weekday trends, plus the same counts relabelled relative to release
    (R-3 Mon, R-2 Tue, R-1 Wed, R0 Thu, R+1 Fri, ...); release_day_source: config

config release_day: thursday, but the team actually shipped on a Friday some weeks
  → counted against Thursday regardless          # config is taken as given;
                                                  # source says "config", not "observed"

config release_day: "thu" / "thurs" / "Thursday"
  → all read as thursday                        # full name, 3-letter, common short
                                                  # forms; case-insensitive

config release_day: "funday"
  → refused before any fetch, naming the valid weekday names
```

### 17c. Which day an event falls on

An event's weekday is its timestamp in one project timezone: config `timezone`
(IANA name), default UTC. Forges don't expose a person's own timezone, so no
per-person reading. The output names the timezone, so a reader knows a "Thursday"
peak may be a far-from-UTC reviewer's Wednesday evening. Over two weeks or more the
boundary smear tends to average out; the report shows how many of each weekday the
window held, so a short window is visible on its face.

```
no timezone configured, comment at 2026-10-15T02:00:00Z (a Thursday in UTC)
  → weekday thu; output timezone: "UTC"

config timezone: Africa/Johannesburg, same comment
  → 04:00 local, weekday thu

config timezone: America/Los_Angeles, same comment
  → 19:00 Wednesday local, weekday wed          # the day boundary moves with the zone

config timezone: Europe/Berlin, window spans the October DST change
  → each event converted with the offset in force at its own instant

config timezone: "UTC+2" / "+02:00"
  → fixed offset, no DST; output timezone: "UTC+02:00"

config timezone: "SAST" / "IST"
  → refused before any fetch: abbreviations are ambiguous (IST is three zones);
    use an IANA name or a fixed offset

window of 9 days, Mon 2026-10-05 to Tue 2026-10-13
  → weekday trends reported, each row with its occurrence count:
    mon 2, tue 2, wed 1, thu 1, fri 1, sat 1, sun 1    # no warning; the counts
                                                         # show how thin each row is
```

### 17d. What is counted

Reviewer = not the PR author, not a bot; live comments only (not pending, not
deleted), as everywhere else in this spec. Every reviewer share is reported in two
units side by side: raw comments, and engagements. An engagement is one §3 reviewer
window: a commit arms the reviewer, their next comment or approval disarms them and
starts the engagement, and only a significant push re-arms them for a new one.
Everything the reviewer says on that PR in between is the same engagement, however
long it spans; there is no time-gap "sitting" (design decision 14). An engagement is
counted on the day of the event that starts it. The gap between the two units is
itself a signal: many comments in few engagements means a few deep reviews.

```
reviewer leaves 10 comments on PR 5 on Tuesday, no push between them
  → tue: { comments: 10, engagements: 1 }

reviewer comments Monday and again Tuesday on PR 5, no significant push between
  → mon: { comments: 1, engagements: 1 }, tue: { comments: 1, engagements: 0 }
                                                # one engagement, however long

reviewer comments Monday; author makes a significant push Tuesday; reviewer
comments Wednesday
  → mon engagements 1, wed engagements 1        # the push re-armed the reviewer

reviewer comments Monday; author makes a sub-threshold push Tuesday; reviewer
comments Wednesday
  → mon engagements 1, wed engagements 0        # small pushes don't re-arm (§3)

three reviewers each leave 1 comment on different PRs on Wednesday
  → wed: { comments: 3, engagements: 3 }        # same total as above would mislead;
                                                  # the pair shows spread vs depth

reviewer comments Tuesday 23:50 and Wednesday 00:10, no push between (project tz)
  → one engagement, counted on tue (the event that started it);
    comments split: tue 1, wed 1

comment by a bot account on Thursday
  → excluded from every reviewer count

comment later deleted, or still pending (unsubmitted review)
  → excluded

PR author replies in their own PR's thread
  → not a reviewer count; goes to the author control (17f)

weekday shares
  → share_of_comments and share_of_engagements per weekday, each summing to 1
    over the window                             # shares, plus the raw counts behind them
```

### 17e. Approvals and merges, kept apart

"Got approved" and "was merged" are independent facts about a PR. Bunching reports
them as two weekday series, and the cohort as a 2x2 of the two. There is no "final
approval" series (it conflated the two). The merge rate is always shown beside the
2x2, so every cell's denominator is visible. §16's
`LOW_APPROVAL_COVERAGE` is unchanged for now; aligning it with this 2x2 is a separate
step (board item `merge-policy-check`).

```
reviewer approves Mon, author pushes, approval goes stale, reviewer re-approves Thu
  → approval events: mon 1, thu 1               # each is review work done that day

PR merged Thu 14:00 (project tz)
  → merges: thu 1                               # keyed on merge time, separate series

cohort of 100 closed PRs: 70 approved+merged, 10 approved+declined,
15 unapproved+merged, 5 unapproved+declined
  → approval_merge: { approved_merged: 70, approved_unmerged: 10,
                      unapproved_merged: 15, unapproved_unmerged: 5,
                      merge_rate: 0.85 }

same cohort
  → no warning; each cell lists its PR numbers so a reader can open them
    (unapproved_merged: [..15 PRs..])           # no warnings in the MVP

PR still open at snapshot, approved
  → counted in approved_unmerged, and the cell reports how many of its PRs are
    still open                                  # open is not the same as declined

cohort of 10: 6 merged, 2 declined, 2 still open
  → merge_rate: 0.75                            # merged / (merged + declined);
                                                  # open PRs have no outcome yet
cohort with no closed PRs
  → merge_rate: null

cohort PRs still open at snapshot, created more than 30 days (config
`bunching.long_open_days`) before it
  → approval_merge.long_open: { older_than_days: 30, n: 2, prs: ["17", "23"] }
                                                # oldest first; drafts included;
                                                  # report content, not a warning
PR open exactly 30 days at snapshot
  → not in long_open                            # "more than" N days

merged or declined PR, however old; pre-window PR still open
  → not in long_open                            # cohort PRs open at snapshot only

PR approved by a bot account (e.g. an auto-approve app)
  → not an approval event; the PR counts as unapproved for the 2x2
```

**Who merged, who closed.** A merged or declined PR in a cell is split by the actor on
its terminal `state_change` (§1h: who merged / who closed; Bitbucket's status-change
row, §1i). The classes, checked in this order:

- `author`: the PR's own author (self-merge; author withdrew or abandoned it)
- `bot`: an account with `is_bot` (§2h), e.g. a policy bot closing PRs
- `unknown`: the event carries no actor id (a GitHub cache entry older than format 2)
- `other`: any other person (a maintainer landed it, or declined it)

The split is finer than §1h's `rejected_by: person | bot`, which stays as it is. No
class is flagged: self-merge and bot closes are normal practice in many projects, and
the split is there so a reader can tell them from review outcomes.

```
cohort of 10 unapproved merged PRs: 8 merged by their author, 2 by a maintainer
  → approval_merge.merged_by.unapproved_merged:
      { author: ["3", ...8 PRs], bot: [], unknown: [], other: ["5", "9"] }
                                                # PR numbers per class, in the
                                                  # cell's order; n is the list
                                                  # length

approved PR merged by its author after the approval
  → merged_by.approved_merged.author             # the split applies to both
                                                  # merged cells

cohort of 168 unapproved declined PRs: 95 closed by their author, 47 by a policy
bot, 26 by maintainers; 105 more still open
  → approval_merge.closed_by.unapproved_unmerged:
      { author: [..95], bot: [..47], unknown: [], other: [..26] }
                                                # still-open PRs are in no class:
                                                  # they have no closer yet
                                                  # (still_open counts them)

approved PR closed unmerged by a maintainer
  → closed_by.approved_unmerged.other

a bot-authored PR (e.g. renovate) closed by its own bot account as superseded
  → closed_by.<cell>.author                      # author is checked before bot;
                                                  # bot_prs section (17h) as usual

GitHub auto-merge: a maintainer enabled it, the forge merged when checks passed
  → the forge's reported merger, taken as given  # classed like any actor: a person
                                                  # is author/other, a merge-queue
                                                  # bot reported as merger is `bot`

terminal state_change with no actor id (old cache entry)
  → class unknown; nothing refetched             # a refetch upgrades the entry

cohort with merged and declined PRs, closers known
  → merge_rate unchanged: merged / (merged + declined)
  → decided_merge_rate: merged / (merged + declined by `other`)
                                                # author withdrawals and bot closes
                                                  # are not review outcomes;
                                                  # unknown closers are left out of
                                                  # both terms and counted in
                                                  # decided_merge_rate_unknown: n

ruff Oct 2026: 321 merged, 170 declined (97 author, 47 bot, 26 other)
  → merge_rate 321 / 491 = 0.65, decided_merge_rate 321 / (321 + 26) = 0.93

cohort whose only declines are author or bot closes, and no merges
  → decided_merge_rate: null                    # no decided outcomes

report: each 2x2 cell shows its count, then its split as "author n, other n,
bot n" (unknown only when n > 0), each class's PR numbers wrapping under it; the
two merge rates side by side, each with its denominator
```

Later option, not MVP: checking merges against a configured pre-merge policy (for
example "2 approvals and no unresolved comments"), see `merge-policy-check`.

### 17f. Author control

The PR authors' own activity by weekday, shown beside the reviewer series so a reader
can tell "busy for everyone" from "busy for reviewers". No ratio is flagged and no
statistical test is run: volume is for reading, not warning.

```
PR author replies in a thread on their own PR on Wednesday
  → author control: wed comments 1; author engagements are §4 author windows
    (a reviewer comment arms the author, their next push or reply starts one)

PR author pushes commits on Wednesday
  → author control: wed pushes 1                # every author push (§1h pusher), not
                                                # only significant ones: live forges
                                                # report 0 lines per push (§1h, §1i)

PR author pushes 2 lines to a 400-line PR on Thursday
  → author control: thu pushes 1                # size is not a filter here

PR opened Wednesday 09:00 with the opening push (a stand-in at open, or a CI run by
09:10); author pushes again 11:00
  → author control: wed pushes 1                # the opening push is opening the PR,
                                                # not iterating on it: an author push
                                                # at or before open, and the first one
                                                # within 10 minutes after (the §1h
                                                # opening slack), are not counted

PR author merges the base branch into their PR on Wednesday
  → author control: wed pushes 0                # base merges are not iteration (§2b)

reviewers did 30% of their commenting on Wednesday, authors 15%
  → both shares shown side by side; no warning

a reviewer who is also the author of another PR in the cohort
  → reviewer on others' PRs, author on their own; each event counted by its role
    in that PR

nobody active on Sunday
  → sun row present with zeros                  # all seven weekdays always listed
```

### 17g. Two windows: event window and cohort

Weekday rhythm is a calendar question, so the weekday series (17d, 17e approval
events and merges, 17f) count every event dated inside the window [start, end],
whichever PR it belongs to. Per-PR measures (weekday of first reviewer engagement,
the 17e 2x2) belong to the PR, so they use the usual creation-date cohort (§1f).
PRs opened before the window are fetched whole and walked over their whole history
(so an engagement armed before `start` is still one engagement); only events inside
the window are counted. They are found by a forge search for PRs created before
`start` and updated at or after it (an over-match only adds PRs that contribute
nothing), or offline by scanning the raw cache. Window bounds are dates read in the
project timezone (17c).

```
window Oct 1 to Oct 31; PR opened Sep 28, reviewer comments Oct 2
  → the comment counts in the weekday series (fri)
    the PR is not in the cohort: no first-engagement row, not in the 2x2

PR opened Oct 30, first reviewer comment Nov 3
  → in the cohort; first engagement weekday tue (Nov 3)  # per-PR: follows the PR
    the Nov 3 comment is not in the weekday series      # outside the event window

PR opened Oct 30, no reviewer engagement by the snapshot
  → in the cohort; first engagement: none (still waiting), counted as such,
    not dropped

PR opened Aug 1, approved Oct 14, merged Oct 15
  → weekday series: approval event wed, merge thu; not in the cohort

comment at 2026-10-31T23:30:00Z, timezone Africa/Johannesburg (01:30 Nov 1 local)
  → outside the window                          # bounds are local dates

PR opened before the window with no event inside it
  → contributes nothing                         # not an error

a narrowed record (§12a, since = window start) handed to bunching
  → used only for the weekday series, never for per-PR metrics, never saved as
    the PR's record; its armable reviewers (assigned, or engaging at any point)
    are treated as armed at `since`
```

### 17i. Opt-in, and supplementing by rerun

Bunching is opt-in: `run --bunching`. The pre-window fetch costs requests, so it never
happens unasked. Data is kept so a later rerun only fetches what is missing: settled
pre-window PRs are fetched whole and cached like any settled PR; only their in-window
events are counted when the report is built.

```
run owner/repo --from 2026-10-01 --to 2026-10-31
  → normal report, no bunching block, no pre-window fetch

run owner/repo --from 2026-10-01 --to 2026-10-31 --bunching
  → report plus a bunching block; fetches pre-window PRs active in the window

plain run, then the same window with --bunching
  → cohort PRs read from the cache; only the pre-window PRs are fetched

same --bunching run repeated
  → no requests for settled PRs, cohort or pre-window; open PRs refetched

--bunching over Oct, later over Sep 15 to Oct 31
  → only PRs not yet cached are fetched

pre-window PR merged Sep 30, reviewed Sep 20 only
  → fetched whole once if needed to learn it has no in-window events, then cached;
    contributes nothing to the October series

--bunching with --no-cache
  → everything fetched, nothing saved; same report

bunching rebuilt offline from the cache (the analyse path), no network
  → same bunching block as the run that fetched it, for the same window

run owner/repo --prs 17,42 --bunching
  → refused before any fetch: bunching needs a --created window
```

No incremental fetching of open PRs: runs are infrequent (every month or two), so
refetching open PRs is cheap enough.

### 17j. Bot-authored PRs

Human review on a bot-authored PR (dependency bumps and the like) is a separate
series beside the main one, never mixed in or dropped. Totals are the sum. More than
light review there reads as a signal about the bot pipeline (could it be checked
mechanically?), which the series' effort signals make visible. Heavy review on a
human PR is likewise context, not a verdict: harder PRs draw more review.

```
human reviewer approves a Renovate PR on Wednesday
  → bot_pr series: wed approval events 1; main series unchanged

human leaves 6 comments over 3 rounds on a Dependabot PR
  → bot_pr series carries its comments, engagements and effort signals
    (17h), same shape as the main series

bot-authored PR: the bot's own pushes and comments
  → excluded (bot activity); no author control row for bot PRs

bot-authored PR: the bot pushes a significant change after review
  → re-arms the reviewers (§3); never follow-through or rework_after_gap
                                                # a bot rebases on its own schedule,
                                                  # not in response to review

bot-authored PR in the cohort
  → in the 2x2 and first-engagement measures, split out as bot-authored
                                                # same split as the series

cohort with no bot-authored PRs
  → bot_pr series present, all zeros            # shape stable across repos
```

### 17k. Wait by opening weekday

Does the day a PR is opened change how long it waits for a first look? One row per
opening weekday (opened, or marked ready, in the project timezone; cohort PRs only),
not a 7x7 opened-by-engaged table: a weekday column loses the wait length ("opened
Thu, seen Wed" is 6 days or 13). Wait = ready to first reviewer engagement: §2's
queue, so draft time is subtracted and weekends too when `exclude_weekends` is on. Still-waiting PRs are their own column and never enter the percentiles.
Beside the rows, a flat count of first engagements by weekday.

```
row per opening weekday
  → { opened: n, wait_p50_h, wait_p90_h, seen_within_1d: share,
      seen_within_3d: share, still_waiting: n }  # thresholds config, default 1d, 3d

37 PRs opened on Fridays, 2 still unreviewed at snapshot
  → fri: opened 37, percentiles and shares over the 35 seen; still_waiting 2

PR opened Fri 16:00, marked draft, ready Mon 09:00, first look Mon 11:00
  → counted on mon, wait 2h                     # ready, not created, starts the clock

opening weekday with 6 PRs
  → p50 and shares given; wait_p90_h null       # p90 needs >= 10 seen PRs;
                                                  # `opened` always shown

opening weekday with no PRs
  → row present: opened 0, everything else null

bot-authored PRs
  → their own rows block, same shape (17j)

first engagements by weekday
  → { mon: n, ..., sun: n } over cohort PRs seen in the window's cohort
```

### 17l. Edges, forges and failures

```
--bunching over a window with no events
  → bunching block present, all zeros; no error

--bunching on Bitbucket
  → pushes are inferred from commit changes (§1i, already marked approximate);
    follow-through and rework_after_gap carry approximate: true

config release_day set, run without --bunching
  → accepted and unused                         # config describes the project

--bunching --tier 3
  → no per-reviewer breakdown                   # never in the MVP, at any tier

pre-window PRs active in the window exceed the search cap
  → refused before fetching them: "narrow the window"   # a smaller set would
                                                         # bias the shares

rate limit hit during the pre-window fetch
  → the usual one-line abort (§12); settled PRs fetched so far stay cached,
    a rerun continues

a pre-window PR returns 404
  → skipped with the usual stderr skip line (no record exists, so no
    fetch_errors entry); bunching block reports pre_window_skipped: n
```

### 17m. Readable report

The bunching block renders for a person as well as in JSON, ordered so the main
question comes first.

```
rendered bunching block, top to bottom
  → header: window, timezone and its source, release_day and its source,
    weekday occurrence counts
  → reviewer weekday table (comments, engagements, approval events, merges, shares)
    beside the author control
  → effort signals per weekday (breadth, depth, follow-through, length bands)
  → wait by opening weekday (17k)
  → approval x merge 2x2 with merge rate; PR numbers per cell
  → bot-PR series last, same layout

release_day configured
  → the reviewer table gets an R-n label column beside the weekday, same rows
                                                # a relabel, not a second table

no release_day
  → no R-n column; header says release_day: none

weekday rows
  → always Mon..Sun in that order, never sorted by volume
```

### 17n. Not supported (MVP)

```
two repos' bunching side by side, or a mapping of which repos go together
  → not supported; run each repo and compare     # cross-repo alignment is a
                                                  # general problem, little value here

holidays, skipped release weeks
  → not marked; they sit in the window as ordinary days
                                                # the reader knows their calendar;
                                                  # config holiday dates are a later option

content-aware comment classification (keyword or LLM)
  → not in the MVP (later option, see settled list)

warnings of any kind
  → none; a stuck-state warning such as stale review requests is a separate item

per-reviewer breakdown
  → none, at any tier
```

### 17h. Effort signals per weekday

Content-free signals beside each weekday's counts, so a deep debugging day reads
differently from a skim day. Reported per weekday and per cohort only; never per
reviewer in the MVP.

- breadth: distinct PRs reviewers touched that day, and comments per PR touched
- thread depth: median depth of threads with reviewer activity that day
- follow-through: share of that day's review engagements (17d) followed by an author
  push on the same PR (any size, not a base merge) within 14 days (config) of the
  engagement's start, before the reviewer's next engagement
- rework after a gap: an author push more than 14 days after the engagement's start,
  with no author push in between, reads as going back to the drawing board, not as
  follow-through; counted separately, on the push's day
- length bands (17a)

```
Tuesday: 10 reviewer comments, all on PR 5
  → tue: { prs_touched: 1, comments_per_pr: 10.0 }

Wednesday: 10 reviewer comments on 10 different PRs
  → wed: { prs_touched: 10, comments_per_pr: 1.0 }

Thursday: reviewer replies at depth 4 in one thread, and starts two new threads
  → thu thread depth median over the three threads with activity that day

review engagement Mon; author makes a significant push Wed; reviewer comments Thu
  → Monday's engagement followed through (counted once, on mon);
    Thursday starts a new engagement

review engagement Mon; author pushes Wed (small) and Thu (significant); reviewer
comments Fri
  → still one follow-through for Monday's engagement     # once per engagement

review engagement Mon; reviewer comments again Tue; author pushes (small) Wed
  → one engagement (Mon), followed through by the Wed push;
    Tuesday's comment is part of Monday's engagement     # no re-arm between

review engagement Oct 1; author's next push Oct 20, no reviewer activity between
  → Oct 1 engagement: no follow-through; one rework_after_gap, on the push's day

review engagement on a PR that is merged before any author push
  → no follow-through                           # merged as-is; not an error

author push by a non-author maintainer (§1h)
  → not follow-through                          # the author didn't iterate

weekday with no reviewer activity
  → effort fields null (not 0)                  # nothing to measure, not "zero depth"
    except rework_after_gap, always 0 or n      # a count of author pushes, which
                                                  # can land on a reviewer-idle day
```

---

## Technology recommendation

### Constraints that emerged from the interview

1. **Python ecosystem** — forge API clients, MCP Python SDK, and the stats stack are all available.
2. **Stateless structured internals** — the strongest architectural push is toward explicit data structures with guaranteed shapes, not toward any particular language.
3. **Forge-neutral record with forge-specific enrichment** — a typed record where the neutral core is always present and enrichment fields are optional per-forge. This is where illegal states being unrepresentable matters most.
4. **Statistical computation** — Spearman correlation, percentiles (p90), medians. Not heavy ML; standard library + one stats library is sufficient.
5. **MCP surface** — needs to serialize cleanly to JSON. Pydantic gives validation + serialization for free.
6. **Extensible config** — size bands, bot patterns, strip profiles, severity thresholds, misinference rules. Config is structured data, not code; validated at load time.
7. **Memory, not CPU** — loading a whole cohort's records into memory at once does not scale to
   large caches. The resource constraint lands on the ingestion/aggregation boundary, not the
   language: **Python + columnar streaming**.

### Recommendation: Python + Pydantic record + DuckDB late-aggregation

Stay in Python — no axis pushes toward a language change. The value is in structure within Python.
**The memory constraint (#7) shapes the ingestion/aggregation boundary** — see the streaming
architecture below.

**Use Pydantic for the forge-neutral record and config.** This is the load-bearing call. The interview surfaced a record with a neutral core + optional forge-specific enrichment, configurable bands and thresholds, and manual overrides that annotate individual fields. Pydantic gives:
- Validation at ingestion (catch malformed backend output at the boundary, not deep in metrics)
- Free JSON serialization/deserialization (MCP and CLI data layer get the same output)
- Optional fields with explicit None vs absent distinction (forge enrichment fields)
- Config models validated at load time, not at use time

**Use `scipy.stats` for Spearman + percentiles.** `scipy.stats.spearmanr` and `numpy.percentile` are the right tools; no heavier dependency needed.

**Structured logging to stderr via Python's `logging` module** — keeps operational output cleanly separated from data output. CLI display layer (Rich or plain text) sits on top; computation layer never touches display.

**Module boundaries to enforce:**
- `backends/` — forge-specific fetch; each backend produces a `ForgeRecord` (Pydantic model)
- `metrics/` — stateless functions over `ForgeRecord`; returns `PRMetrics` and `AggregateMetrics`
- `strip/` — stateless; takes `ForgeRecord` + profile config; returns stripped dict
- `display/` — human rendering only; never imported by metrics or strip
- `mcp/` — thin wrapper over metrics/strip; no business logic

The one tension: Pydantic adds a dependency and slightly more upfront schema work. That upfront work is exactly what's needed — the schema IS the forge-neutral contract.

### Streaming + late aggregation (the #7 consequence)

Records are **JSONL** (one PR-object per line), not one big JSON array — streamable, appendable.
Memory is an architecture question (never eagerly `json.loads` a whole cohort), not a language one.

**Four streamable stages:**
```
backends (Pydantic) → records JSONL (de-anon cache, 0700) → per-PR compute (Python, 1 PR at a time;
  anonymization + tier projection applied here) → DuckDB late-aggregation → display + dashboard
```

- **Streaming records-access primitive**: one loader yielding `(repo, pr_id, record)`, with the
  `{repo}_{id}.json` cache convention, `created_on` cohort gate (§1f), `--exclude`, and malformed-skip
  built in. Every consumer reads records through it.
- **DuckDB at the aggregation boundary; per-PR state machines stay pure Python.** Arm/disarm (§3),
  draft intervals (§2c), consensus/K-anchor (§2a), thread reconstruction are *sequential per-PR walks*
  — one PR is bounded memory; don't vectorize them into SQL. DuckDB does
  the cross-PR work: medians/p90/quantiles, size-binning, Spearman, rollups, and the **late
  aggregation** the §6 second-order metrics require (retain per-PR / per-pair rows; do not pre-collapse
  to medians in compute — "ratio of medians ≠ median of ratios").
- **Dashboard as a first-class output surface**: render the *tier-1 (and self tier-2)* aggregate to a
  self-contained, theme-aware, private-by-default HTML artifact. Scoped to the shareable tiers by
  construction (§"Output granularity"); tier-3 never reaches it. `display/` stays for the terminal.
- **`scipy.stats` vs DuckDB natives:** Spearman/percentiles can come from either; prefer DuckDB
  `quantile_cont`/`corr`-over-ranks at the boundary so the stats travel with the query, `scipy` only
  where a native is missing. One stats surface; no private per-analysis median/percentile helpers.

### Review bunching (§17)

Constraints from the §17 cases:

1. **Event-level, cross-PR, one pass.** The weekday series (17d-17f, 17h, 17j) count
   events from every PR active in the window, including pre-window PRs (17g). Each PR
   contributes a handful of per-weekday increments, so the cross-PR work is counters,
   not a query engine.
2. **Sequential per-PR walks.** Engagements as §3 windows (17d), follow-through and rework_after_gap
   (17h) and ready-to-first-look waits (17k) are ordered walks over one PR's events,
   the same shape as §3's arm/disarm. Plain Python per PR, bounded memory.
3. **Percentiles over small row sets.** p50/p90 in 17k run over one row per cohort PR
   per opening weekday; numpy (already a dependency) is enough.
4. **Timezones.** IANA names plus fixed offsets, DST per instant (17c): stdlib
   `zoneinfo` and `datetime.timezone`. On Linux it uses the system tz database; a
   Windows user would need the `tzdata` package.
5. **Validated config** (release_day spellings, timezone, band and day thresholds,
   17a-17c, 17h, 17k): the existing Pydantic config path, refusing before any fetch.
6. **Narrowing equivalence** (17g, §12a): the test for every `since` path is "equals
   the whole fetch filtered"; with settled PRs fetched whole (17i), narrowing is a
   filter at report time, so the first build needs no forge-specific early stop.

**Recommendation: build it inside the existing Python package, with no new
dependency.** A stream over records, one PR at a time, folds each PR into weekday
accumulators and emits one wait row per cohort PR; rendering goes through the existing
renderer. The tension with the DuckDB late-aggregation recommendation above resolves
in favour of plain Python here: bunching's aggregates are sums plus one percentile over
at most a cohort's rows, which doesn't earn a query engine. If DuckDB lands for the
§6 metrics, bunching's accumulators move onto it unchanged in meaning. Whether the
record loader itself streams at multi-GB cache sizes is the board item's step 3, a
separate check.
