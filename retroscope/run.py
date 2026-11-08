"""retroscope runner — point it at a real repo + PR numbers, get a report.

    retroscope run psf/requests --prs 6432,6410 --out report.json
    retroscope run OCA/sale-workflow OCA/purchase-workflow --created 2026-04-01..2026-06-30
    retroscope run atlassian/some-repo --forge bitbucket --prs 239
    retroscope analyse psf/requests          # offline: every cached PR, no network

Wires the forge's live transport through the already-tested pipeline seams:
    fetch.get(transport) -> _flatten -> <forge>.to_record -> compute_pr_metrics
    -> aggregate -> AggregateMetrics.model_dump(mode="json")

This is the integration glue BELOW the spec test boundary (the seams it composes
are each contract-tested; this file is the first real end-to-end path). Emits the
aggregate as JSON to --out or stdout, and with --save LABEL keeps it (plus a
reproducibility manifest) under ~/.retroscope/runs/. Raw forge responses are cached
under ~/.retroscope/records/ (closed PRs reused, open ones refetched; --refresh,
--no-cache); `analyse` recomputes from that cache alone, each PR against its own
fetch time, so re-analysis is cheap and offline. Per-PR fetch failures are
reported and skipped, never fatal to the batch.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import pathlib
import re
import secrets
import subprocess
import sys

import uvicorn

from retroscope import credentials, fetch, identity, render, serve, tiers
from retroscope.aggregate import aggregate
from retroscope.backends import bitbucket, github
from retroscope.bunching import compute_bunching
from retroscope.config import load_config
from retroscope.configfile import load_config_files
from retroscope.metrics import compute_pr_metrics
from retroscope.rawstore import RawStore, is_settled
from retroscope.transports.github_http import (DEFAULT_TIMEOUT_SECONDS, GitHubTransport,
                                               search_pr_numbers)
from retroscope.transports.github_http import \
    search_active_pr_numbers as search_github_active_pr_numbers
from retroscope.transports.bitbucket_http import BitbucketTransport
from retroscope.transports.errors import ForgeError
from retroscope.transports.bitbucket_http import \
    search_pr_numbers as search_bitbucket_pr_numbers
from retroscope.transports.bitbucket_http import \
    search_active_pr_numbers as search_bitbucket_active_pr_numbers


def _now_iso():
    return _dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _home():
    """Runs and raw records live OUTSIDE the repo ($RETROSCOPE_HOME overrides)."""
    return pathlib.Path(os.environ.get("RETROSCOPE_HOME")
                        or pathlib.Path.home() / ".retroscope")


def _runs_home():
    """Run outputs: derived, dated, reproducible from inputs."""
    return _home() / "runs"


def _retroscope_commit():
    """The code that produced a run (None if not a git checkout); '+dirty' if edited."""
    here = pathlib.Path(__file__).resolve().parent
    try:
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=here, capture_output=True,
                             text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "."], cwd=here,
                               capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return sha + ("+dirty" if dirty else "")


def save_run(label, cohort, config, text, argv_options, command="run", snapshots=()):
    """Write <runs>/<where>/<UTC stamp>-<label>/{aggregate,manifest}.json, where
    <where> is <owner>-<repo> for one repo and `pooled` for several. The manifest
    records what is needed to reproduce the run — the resolved cohort membership,
    never the token — and the snapshot span (§1f): cached PRs may have been
    fetched on different days."""
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip("-")
    where = next(iter(cohort)).replace("/", "-") if len(cohort) == 1 else "pooled"
    run_dir = _runs_home() / where / (f"{stamp}-{slug}" if slug else stamp)
    run_dir.mkdir(parents=True, exist_ok=False)
    (run_dir / "aggregate.json").write_text(text)
    manifest = {
        "command": command, "label": label, "cohort": cohort,
        "snapshot": ({"earliest": min(snapshots), "latest": max(snapshots)}
                     if snapshots else None),
        "created_at": _now_iso(), "retroscope_commit": _retroscope_commit(),
        "config": config, "options": argv_options,
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return run_dir


# ── forges: what differs per forge, looked up at call time ──────────────────
FORGES = ("github", "bitbucket")
# metadata field holding the creation time
_CREATED_KEY = {"github": "created_at", "bitbucket": "created_on"}


def _transport(forge, owner, repo, pr, token, timeout):
    cls = BitbucketTransport if forge == "bitbucket" else GitHubTransport
    return cls(owner, repo, pr, token=token, timeout=timeout)


def _to_record(forge):
    return bitbucket.to_record if forge == "bitbucket" else github.to_record


def _search(forge, owner, repo, created, token, timeout):
    """PR numbers created in the (from, to) date range, every state (§1f)."""
    search = search_bitbucket_pr_numbers if forge == "bitbucket" else search_pr_numbers
    return search(owner, repo, *created, token=token, timeout=timeout)


def search_active_pr_numbers(forge, owner, repo, before, token, timeout):
    """PR numbers created before the `before` date and updated since: the pre-window
    PRs a bunching window may hold events from (§17, B1)."""
    search = (search_bitbucket_active_pr_numbers if forge == "bitbucket"
              else search_github_active_pr_numbers)
    return search(owner, repo, before, token=token, timeout=timeout)


def _flatten(record):
    """Merge fetch.get's segmented record into the flat dict a backend's to_record maps.

    fetch.get returns {metadata: <PR obj>, activity: {...}, diffstat: {...},
    comments: {...}}, each segment a dict of the forge's lists. to_record wants
    those all at the top level, so spread the PR object and each segment's sub-keys.
    """
    raw = dict(record.get("metadata") or {})
    for part in ("activity", "diffstat", "comments"):
        segment = record.get(part)
        if isinstance(segment, dict):
            raw.update(segment)
    return raw


def analyse_prs(owner, repo, pr_numbers, token=None, config=None,
                timeout=DEFAULT_TIMEOUT_SECONDS, store=None, refresh=False, seen=None,
                forge="github"):
    """One repo's PRs → AggregateMetrics; see `analyse_cohort`."""
    return analyse_cohort({f"{owner}/{repo}": pr_numbers}, token=token, config=config,
                          timeout=timeout, store=store, refresh=refresh, seen=seen,
                          forge=forge)


def analyse_cohort(cohort, token=None, config=None, timeout=DEFAULT_TIMEOUT_SECONDS,
                   store=None, refresh=False, seen=None, forge="github"):
    """Fetch + compute metrics for {"owner/repo": [pr, ...]} → one pooled
    AggregateMetrics. Skips fetch failures.

    A PR whose metadata is missing (LookupError) or stalls (TimeoutError) is skipped
    and reported. A transport ForgeError (rate limit, auth) propagates:
    it would fail every remaining PR too, and skipping them all would quietly shrink
    the cohort instead of stopping the run.

    With a `store`, a settled (closed) PR's raw payload is reused from the cache
    instead of refetched (`refresh` forces a refetch); open PRs are always
    refetched, and only complete fetches are saved. The analysis is identical
    either way — the cache holds the forge's raw responses, not derived data.
    `seen`, if given, collects (repo, pr, snapshot) for each PR analysed. Every repo
    in the cohort is on `forge`.
    """
    config = config or {}
    now = _now_iso()
    gathered = (item for full, prs in cohort.items()
                for item in _gather(forge, *full.split("/", 1), prs, token, config,
                                    timeout, store, refresh, now))
    return _analyse_resources(gathered, config, seen, forge)


def _gather(forge, owner, repo, pr_numbers, token, config, timeout, store, refresh, now,
            skipped=None):
    """Yield (repo, pr, resources, snapshot) per PR — from the cache if settled, else
    the network. `snapshot` is the "now" its censored clocks resolve against (§1f).
    `skipped`, if given, collects (repo, pr) for each PR skipped."""
    name = f"{owner}/{repo}"
    for pr in pr_numbers:
        cached = store.load(forge, owner, repo, pr) if store else None
        if cached is not None and is_settled(cached) and not refresh:
            # a cached payload's snapshot is when it was FETCHED, not this run (§1f)
            resources, snapshot = cached["resources"], cached["fetched_at"]
            status = "ok (cached)"
        else:
            transport = _transport(forge, owner, repo, pr, token, timeout)
            try:
                result = fetch.get(name, pr, config=config, transport=transport)
            except (LookupError, TimeoutError) as exc:   # metadata missing/stalled → skip
                print(f"  {name}#{pr}: skipped ({exc})", file=sys.stderr)
                if skipped is not None:
                    skipped.append((name, pr))
                continue
            for res, err in result.fetch_errors.items():  # non-core gaps: report, keep going
                print(f"  {name}#{pr}: partial — {res} failed ({err})", file=sys.stderr)
            resources, snapshot, status = result.record, now, "ok"
            if store and not result.fetch_errors:        # never freeze a gap into the cache
                store.save(forge, owner, repo, pr, resources, now)
        yield name, pr, resources, snapshot
        print(f"  {name}#{pr}: {status}", file=sys.stderr)


def analyse_cached(owner, repo, pr_numbers=None, config=None, store=None, seen=None,
                   created=None, forge="github"):
    """One repo, offline → AggregateMetrics; see `analyse_cached_cohort`."""
    return analyse_cached_cohort({f"{owner}/{repo}": pr_numbers}, config=config,
                                 store=store, seen=seen, created=created, forge=forge)


def analyse_cached_cohort(cohort, config=None, store=None, seen=None, created=None,
                          forge="github"):
    """Offline: compute metrics purely from the raw-record cache → AggregateMetrics.

    Never touches the network. A repo mapped to None means every cached PR for it,
    narrowed to `created` = (from, to) dates if given — membership read from each
    cached PR's own created_at (§1f). A requested PR missing from the cache is
    skipped and reported. Each PR resolves against its own fetch time (§1f), so on
    a warm cache this equals `analyse_cohort` — and an open PR re-analysed later
    keeps the clocks it had when fetched rather than growing them over events that
    were never seen.
    """
    config = config or {}
    return aggregate(cached_pr_metrics(cohort, config, store, seen, created,
                                       forge=forge), config)


def cached_pr_metrics(cohort, config=None, store=None, seen=None, created=None,
                      progress=True, forge="github"):
    """Offline: the cohort's per-PR metrics from the raw cache, not yet aggregated —
    what a slice (§7b) narrows. Same membership rules as `analyse_cached_cohort`;
    `progress` prints a line per PR (skipped ones are always reported)."""
    config = config or {}
    store = store or RawStore(_home() / "records")
    gathered = (item for full, prs in cohort.items()
                for item in _gather_cached(forge, *full.split("/", 1), prs, store, created,
                                           progress))
    return _pr_metrics(gathered, config, seen, forge)


def _created_in(forge, envelope, created):
    metadata = envelope["resources"].get("metadata") or {}
    day = (metadata.get(_CREATED_KEY[forge]) or "")[:10]
    return created[0] <= day <= created[1]          # ISO dates compare as strings


def _gather_cached(forge, owner, repo, pr_numbers, store, created=None, progress=True):
    """Yield (repo, pr, resources, snapshot) from the cache only."""
    name = f"{owner}/{repo}"
    if pr_numbers is None:
        pr_numbers = store.prs(forge, owner, repo)
    for pr in pr_numbers:
        cached = store.load(forge, owner, repo, pr)
        if cached is None:
            print(f"  {name}#{pr}: skipped (not in the raw cache; `retroscope run` "
                  f"fetches it)", file=sys.stderr)
            continue
        if created and not _created_in(forge, cached, created):
            continue                                     # outside the cohort window
        yield name, pr, cached["resources"], cached["fetched_at"]
        if progress:
            print(f"  {name}#{pr}: ok (cached, fetched {cached['fetched_at']})",
                  file=sys.stderr)


def _analyse_resources(gathered, config, seen=None, forge="github"):
    """Raw forge resources → metrics per PR → AggregateMetrics. No I/O."""
    return aggregate(_pr_metrics(gathered, config, seen, forge), config)


def _pr_metrics(gathered, config, seen=None, forge="github"):
    """Raw forge resources → PRMetrics per PR, each against its own snapshot. No I/O."""
    metrics = []
    for record in _records(gathered, config, seen, forge):
        metrics.append(compute_pr_metrics(record, config, now=record.metadata.fetched_at))
    return metrics


def _records(gathered, config, seen=None, forge="github"):
    """Raw forge resources → ForgeRecord per PR, stamped with its snapshot. No I/O."""
    to_record = _to_record(forge)
    for name, pr, resources, snapshot in gathered:
        if seen is not None:
            seen.append((name, pr, snapshot))
        yield to_record(_flatten(resources), config=config, fetched_at=snapshot)


def _repo_arg(value):
    if value.count("/") != 1 or not all(value.split("/")):
        raise argparse.ArgumentTypeError(f"{value!r}: expected owner/repo, e.g. psf/requests")
    return value


def _window_arg(value):
    """FROM..TO as YYYY-MM-DD dates, inclusive (GitHub's `created:` range syntax)."""
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})", value)
    if not m or m.group(1) > m.group(2):
        raise argparse.ArgumentTypeError(
            f"{value!r}: expected FROM..TO dates, e.g. 2026-04-01..2026-06-30")
    for day in m.groups():
        _dt.date.fromisoformat(day)                     # rejects 2026-02-30
    return m.group(1), m.group(2)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="retroscope")
    sub = parser.add_subparsers(dest="command", required=True)

    # options both commands share: what to analyse and where the report goes
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("repos", nargs="+", type=_repo_arg, metavar="owner/repo",
                        help="one or more repos, e.g. OCA/sale-workflow; several are "
                             "pooled into one cohort (break down with a repo lens)")
    common.add_argument("--forge", choices=FORGES, default="github",
                        help="where the repos live (default github); every repo in one "
                             "run is on the same forge")
    common.add_argument("--created", type=_window_arg, default=None, metavar="FROM..TO",
                        help="cohort = PRs created in this date range, inclusive "
                             "(e.g. 2026-04-01..2026-06-30) — open, merged and "
                             "declined alike (§1f)")
    common.add_argument("--out", default=None, help="write JSON here (default: stdout)")
    common.add_argument("--save", default=None, metavar="LABEL",
                        help="also save aggregate + manifest under ~/.retroscope/runs/"
                             "<owner>-<repo>|pooled/<UTC stamp>-LABEL/ "
                             "($RETROSCOPE_HOME overrides)")
    common.add_argument("--config", action="append", default=None, metavar="TOML",
                        help="TOML config file (repeatable); later files layer over "
                             "earlier, e.g. --config workspace.toml --config repo.toml. "
                             "Sets any Config field: [bots] force_bot/force_human, "
                             "[cadence] window_hours, [lenses.*], size_bands, …")
    common.add_argument("--tier", type=int, default=1, choices=(1, 2, 3),
                        help="output granularity (§14b): 1 = team-level blocks only "
                             "(default); 3 = adds per-person and per-PR blocks "
                             "(by_reviewer, scrutiny, prs, ...) — local use only; "
                             "2 (self vs team) is not built yet")
    common.add_argument("--named", action="store_true",
                        help="keep logins in the tier-3 blocks (default: per-run codes "
                             "R1/B1…, §14a); needs --tier 3 — local use only")
    common.add_argument("--cadence-window-hours", type=float, default=None,
                        help="release cadence window in hours (e.g. 168 for weekly); "
                             "enables the *_windows age fields and *_severity grading. "
                             "Overlays [cadence].window_hours from any --config file")
    common.add_argument("--bunching", action="store_true",
                        help="add a review-bunching block (§17): weekday rhythm of "
                             "review by event date; run also fetches PRs opened before "
                             "the --created window that were active in it")

    run = sub.add_parser("run", parents=[common],
                         help="fetch PRs from the forge (reusing the raw cache) and "
                              "analyse them")
    run.add_argument("--prs", default=None,
                     help="comma-separated PR numbers, e.g. 6432,6410 (one repo only; "
                          "else give --created)")
    run.add_argument("--token", default=None,
                     help="forge token (else $GITHUB_TOKEN / $BITBUCKET_TOKEN, then "
                          "[github] / [bitbucket] token in ~/.retroscope/credentials.toml, "
                          "chmod 600); raises the rate limit. A Bitbucket API token also "
                          "needs $BITBUCKET_EMAIL or email in the file")
    run.add_argument("--refresh", action="store_true",
                     help="refetch every PR, including closed ones already in the raw "
                          "cache (~/.retroscope/records; open PRs are always refetched)")
    run.add_argument("--no-cache", action="store_true",
                     help="neither read nor write the raw-record cache")
    run.add_argument("--request-timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS,
                     metavar="SECONDS",
                     help=f"per-request forge timeout (default {DEFAULT_TIMEOUT_SECONDS:g}s); "
                          "a PR whose fetch stalls past it is skipped and reported")

    offline = sub.add_parser("analyse", parents=[common],
                             help="analyse PRs from the raw cache only — no network")
    offline.add_argument("--prs", default=None,
                         help="comma-separated PR numbers, one repo only (default: every "
                              "cached PR, or those in --created); each resolves against "
                              "its own fetch time")
    page = sub.add_parser("render", help="write a saved run as one static HTML report "
                                         "(team-level figures only, §7a)")
    page.add_argument("run", metavar="RUN",
                      help="a saved run directory, or an aggregate.json")
    page.add_argument("--out", default=None,
                      help="write the page here (default: report.html beside the run)")
    view = sub.add_parser("serve", help="serve a saved run's cohort as a live, sliceable "
                                        "report on localhost (§7c)")
    view.add_argument("run", metavar="RUN", help="a saved run directory")
    view.add_argument("--host", default="127.0.0.1",
                      help="interface to bind (default 127.0.0.1: this machine only)")
    view.add_argument("--port", type=int, default=8471, help="port (default 8471)")
    args = parser.parse_args(argv)
    if args.command == "render":
        return _render(args, parser)
    if args.command == "serve":
        return _serve(args, parser)

    try:
        tiers.check(args.tier)
    except ValueError as exc:
        parser.error(str(exc))
    if args.named and args.tier != 3:
        parser.error("--named needs --tier 3 (names only appear on per-person blocks)")
    if args.prs and args.created:
        parser.error("give --prs or --created, not both")
    if args.prs and len(args.repos) > 1:
        parser.error("--prs names one repo's PRs; for several repos use --created")
    if args.command == "run" and not (args.prs or args.created):
        parser.error("run needs --prs or --created")
    pr_numbers = [int(p) for p in args.prs.split(",") if p.strip()] if args.prs else None

    # TOML files first (workspace defaults, then per-repo override), then overlay
    # the CLI cadence flag on top so an explicit --cadence-window-hours always wins.
    config = load_config_files(args.config) if args.config else {}
    if args.cadence_window_hours:
        cadence = config.get("cadence")
        config["cadence"] = {**cadence, "window_hours": args.cadence_window_hours} \
            if isinstance(cadence, dict) else {"window_hours": args.cadence_window_hours}
    try:                        # a bad lens rule / typo fails now, not after fetching
        load_config(config)
    except ValueError as exc:
        parser.error(f"invalid config: {exc}")

    if args.bunching and args.prs:
        parser.error("--bunching reads weekdays over a --created window; it cannot "
                     "take --prs")
    if args.bunching and not args.created:
        parser.error("--bunching needs --created FROM..TO, the window it reads")
    seen = []
    options = {"forge": args.forge, "config_files": args.config, "created": args.created,
               "cadence_window_hours": args.cadence_window_hours,
               "identities": "named" if args.named else "coded", "tier": args.tier,
               "bunching": args.bunching}
    block = None
    if args.command == "run":
        # §12b: the file fills what --token and the environment leave unset
        try:
            stored = ({} if args.token else
                      credentials.load(_home() / credentials.FILENAME))
        except credentials.CredentialsError as exc:
            print(f"retroscope: {exc}", file=sys.stderr)
            return 2
        try:
            with credentials.overlay(stored):
                cohort, agg, block = _run_fetch(args, pr_numbers, config, seen)
        except ForgeError as exc:   # rate limit, auth, refused search: the user's fix
            hint = "" if args.no_cache else (
                "; PRs fetched in full before this are cached, rerun to continue")
            print(f"retroscope: aborted: {exc}{hint}", file=sys.stderr)
            return 1
        options.update(request_timeout=args.request_timeout,
                       refresh=args.refresh, no_cache=args.no_cache)
    else:
        cohort = {full: pr_numbers for full in args.repos}
        scope = (f"{len(pr_numbers)} PR(s)" if pr_numbers else
                 f"cached PRs created {args.created[0]}..{args.created[1]}"
                 if args.created else "every cached PR")
        print(f"retroscope: {', '.join(args.repos)}: {scope}, offline", file=sys.stderr)
        agg = analyse_cached_cohort(cohort, config=config, seen=seen,
                                    created=args.created, forge=args.forge)
        if args.bunching:
            block = cached_bunching(args.repos, args.created, config, forge=args.forge)
    payload = agg.model_dump(mode="json")
    if block is not None:
        payload["bunching"] = block
    if not args.named:          # §14a: one projection for stdout, --out and --save alike
        payload = identity.code_output(payload, salt=secrets.token_hex(16))
    payload = tiers.project(payload, args.tier)          # §14b: after coding, same boundary

    text = json.dumps(payload, indent=2)
    if args.out:
        with open(args.out, "w") as fh:
            fh.write(text)
        print(f"wrote {args.out} ({payload['summary'].get('n_prs', 0)} PRs aggregated)",
              file=sys.stderr)
    elif not args.save:
        print(text)
    if args.save is not None:
        # membership as analysed: what was asked for, resolved (search / cache listing)
        resolved = {full: [pr for name, pr, _ in seen if name == full] for full in cohort}
        pinned = {full: (prs if prs is not None else resolved[full])
                  for full, prs in cohort.items()}
        run_dir = save_run(args.save, pinned, config, text, options,
                           command=args.command, snapshots=[snap for *_, snap in seen])
        print(f"saved run to {run_dir}", file=sys.stderr)
    return 0


def _run_fetch(args, pr_numbers, config, seen):
    """`run`'s network half: resolve the cohort (named PRs, or the created-range
    search) and fetch + analyse it. With --bunching, also the pre-window PRs active
    in the window, both searches before any fetch. Returns (cohort, aggregate,
    bunching block or None)."""
    if pr_numbers is not None:
        cohort = {args.repos[0]: pr_numbers}
    else:                       # membership gate on created_on (§1f), pinned in the manifest
        cohort = {}
        for full in args.repos:
            cohort[full] = _search(args.forge, *full.split("/", 1), args.created,
                                   args.token, args.request_timeout)
            print(f"retroscope: {full}: {len(cohort[full])} PR(s) created "
                  f"{args.created[0]}..{args.created[1]}", file=sys.stderr)
    pre_window = {}
    if args.bunching:           # pre-window PRs active in the window (§17i, B1)
        start = args.created[0]
        for full in args.repos:
            members = set(cohort[full])
            found = search_active_pr_numbers(args.forge, *full.split("/", 1), start,
                                             args.token, args.request_timeout)
            pre_window[full] = [pr for pr in found if pr not in members]
            print(f"retroscope: {full}: {len(pre_window[full])} pre-window PR(s) "
                  f"active from {start}", file=sys.stderr)
    total = sum(len(v) for v in cohort.values())
    print(f"retroscope: {total} PR(s) across {len(cohort)} repo(s)", file=sys.stderr)
    store = None if args.no_cache else RawStore(_home() / "records")
    if not args.bunching:
        agg = analyse_cohort(cohort, token=args.token, config=config,
                             timeout=args.request_timeout, store=store,
                             refresh=args.refresh, seen=seen, forge=args.forge)
        return cohort, agg, None

    now, skipped, metrics = _now_iso(), [], []

    def gather(prs_by_repo, skips=None):
        for full, prs in prs_by_repo.items():
            yield from _gather(args.forge, *full.split("/", 1), prs, args.token, config,
                               args.request_timeout, store, args.refresh, now, skips)

    def records():              # one pass: cohort records also feed the aggregate
        for record in _records(gather(cohort), config, seen, args.forge):
            metrics.append(compute_pr_metrics(record, config,
                                              now=record.metadata.fetched_at))
            yield record
        yield from _records(gather(pre_window, skipped), config, forge=args.forge)

    block = compute_bunching(records(), args.created, config, forge=args.forge)
    block["pre_window_skipped"] = len(skipped)
    return cohort, aggregate(metrics, config), block


def cached_bunching(repos, created, config=None, store=None, forge="github"):
    """Offline: the bunching block from the raw cache alone (§17i). Feeds the cached
    PRs created in `created` (the cohort, as `analyse --created` reads it), then those
    created before it whose fetch is not older than its start: an envelope fetched
    before the window cannot hold an in-window event. A pre-window PR the forge
    refused is simply absent here, so pre_window_skipped is 0."""
    config = config or {}
    store = store or RawStore(_home() / "records")
    start = created[0]

    def gathered(in_cohort):
        for full in repos:
            owner, repo = full.split("/", 1)
            for pr in store.prs(forge, owner, repo):
                env = store.load(forge, owner, repo, pr)
                if env is None:
                    continue
                if in_cohort:
                    if not _created_in(forge, env, created):
                        continue
                else:
                    metadata = env["resources"].get("metadata") or {}
                    day = (metadata.get(_CREATED_KEY[forge]) or "")[:10]
                    if not day or day >= start or (env["fetched_at"] or "")[:10] < start:
                        continue
                yield full, pr, env["resources"], env["fetched_at"]

    def records():
        yield from _records(gathered(True), config, forge=forge)
        yield from _records(gathered(False), config, forge=forge)

    return compute_bunching(records(), created, config, forge=forge)


def _render(args, parser):
    path = pathlib.Path(args.run).expanduser()
    agg_file = path / "aggregate.json" if path.is_dir() else path
    if not agg_file.is_file():
        parser.error(f"no aggregate.json at {path}")
    manifest_file = agg_file.parent / "manifest.json"
    manifest = json.loads(manifest_file.read_text()) if manifest_file.is_file() else None
    out = pathlib.Path(args.out) if args.out else agg_file.parent / "report.html"
    out.write_text(render.render_html(json.loads(agg_file.read_text()), manifest))
    print(f"wrote {out}", file=sys.stderr)
    return 0


def _serve(args, parser):
    """§7c: the run's cohort from the raw cache, metrics once, one slice per view."""
    manifest_file = pathlib.Path(args.run).expanduser() / "manifest.json"
    if not manifest_file.is_file():
        parser.error(f"no manifest.json in {args.run} (serve takes a saved run directory)")
    manifest = json.loads(manifest_file.read_text())
    config = manifest.get("config") or {}
    seen = []
    print(f"retroscope: loading {sum(len(v) for v in manifest['cohort'].values())} PR(s) "
          f"from the raw cache…", file=sys.stderr)
    forge = (manifest.get("options") or {}).get("forge", "github")   # older runs: github
    prs = cached_pr_metrics(manifest["cohort"], config, seen=seen, progress=False,
                            forge=forge)
    viewer = serve.Viewer(manifest, prs, config, [snap for _, _, snap in seen],
                          commit=_retroscope_commit())
    viewer.page(viewer.parse([]))                      # warm the whole-cohort view
    print(f"retroscope: serving {manifest.get('label') or args.run} on "
          f"http://{args.host}:{args.port}/", file=sys.stderr)
    uvicorn.run(serve.build_app(viewer), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
