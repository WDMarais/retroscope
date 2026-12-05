# retroscope

PR-review-process analytics for GitHub and Bitbucket Cloud. retroscope fetches a cohort
of pull requests, normalises each forge's payloads into one forge-neutral record, computes
per-PR metrics, and aggregates them into a team-level picture of where review time goes:
waiting in the queue, in active review, or waiting to be merged after approval.

It is built to resist the usual ways PR metrics mislead:

- **Distributions, not single numbers.** Every duration reports median, p90 and mean
  together; a mean far above the median is itself a reported signal.
- **Whole population, censored honestly.** Open, merged and declined PRs are all in the
  cohort. An open PR with no review yet contributes a growing lower bound
  (`now - opened_at`), never a null that silently drops the slowest cases.
- **Zeros kept, negatives flagged.** An instant approve-and-merge is a real 0h and stays
  in the median. Negative durations (post-merge approvals and similar artifacts) are
  excluded and flagged as data-quality issues, never clamped to zero.
- **Rank correlation for size vs latency.** Spearman plus size-binned medians, never a
  Pearson scalar; the output names the method.
- **Misinference flags.** A post-processing pass mechanically flags common ways a single
  field gets misread.
- **Association, not causation.** Relational metrics (scrutiny ratio, head-to-head,
  review leverage) are labelled as associations.

## Output tiers

Per-person rows are computed internally (a distribution needs them), but what leaves the
machine is a separate choice:

| Tier | Emits | Use |
|---|---|---|
| 1 (default) | team-level distributions, PR-shape mix, where in the pipeline PRs stall | shareable |
| 2 | one person against the anonymised team distribution | self only (not built yet) |
| 3 | per-person and per-PR blocks, codes R1/B1... (or logins with `--named`) | local only |

Anonymisation is disclosure hygiene, not anonymity: the protection is in what granularity
is rendered, so the default output never ranks people.

## Quickstart

Requires Python 3.10+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
# PRs created in a quarter, team-level output
uv run retroscope run pytest-dev/pytest --created 2026-04-01..2026-06-30 \
    --config configs/compare.toml --save q2
# re-analyse from the raw cache, no network
uv run retroscope analyse pytest-dev/pytest --created 2026-04-01..2026-06-30
# a saved run as a static HTML report, or a live sliceable one on localhost
uv run retroscope render ~/.retroscope/runs/<run-dir>
uv run retroscope serve ~/.retroscope/runs/<run-dir>
```

A token raises the forge rate limit: `--token`, `$GITHUB_TOKEN` / `$BITBUCKET_TOKEN`
(plus `$BITBUCKET_EMAIL` for a Bitbucket API token), or `~/.retroscope/credentials.toml`
(chmod 600). `configs/` has example layered configs: workspace defaults, per-repo bot
lists and lenses (OCA, elasticsearch), and a cross-project comparison.

## How it was built

retroscope was specified before it was written, and the repo keeps the artefacts:

- `spec.md`: the behavioural spec, black-box input/output cases with no prescription
  on internals, plus the settled design decisions and why.
- `tests/spec/`: a red test suite derived section by section from the spec, written
  before the implementation and turned green module by module.
- `ARCHITECTURE.md`: the internal design, decided against that suite.

Most of the code was written by LLM agents working through that pipeline; the spec,
the architecture decisions and the verification are mine.

## Tests

```sh
uv run pytest -q
```

## Licence

MIT. See [LICENSE](LICENSE).
