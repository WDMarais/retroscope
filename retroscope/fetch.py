"""Mode A — deep single-PR fetch, `get` (§12).

Returns the full forge-neutral record + forge-specific enrichment; NO strip (strip is
a separate explicit step). Failure escalation is a CONSUMER-level concern, not fetch:
`get` exits zero if metadata succeeds, recording missing resources in `fetch_errors`
and warning to stderr. `--require` makes the warning prominent but does NOT change exit
behaviour. (metrics/analytics hard-fail on missing computation inputs — that's §12,
enforced in the metrics layer, not here.)

`transport` is injected (harness convenience) so escalation is testable without a live
forge — flagged for architecture-proposer. `transport.fetch(name)` resolves a named
resource or raises; `get` treats one name (metadata) as core and the rest as non-core.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Any

# metadata is the CORE resource: without it there is no PR to speak of, so its
# fetch failure aborts the whole call (nothing written). Everything else is
# non-core — a failure is recorded and warned, never fatal (exit-zero semantics).
CORE = "metadata"
NON_CORE = ("activity", "diffstat", "comments")


@dataclass
class FetchResult:
    """In-memory result of a deep single-PR fetch.

    record           -- assembled forge-neutral record: metadata plus whichever
                        non-core resources were fetched successfully. Never None
                        once metadata succeeds (a metadata failure raises instead
                        of returning), so `record is not None` == "the PR exists".
    fetch_errors     -- resource name -> the exception raised fetching it. A truthy
                        entry means "attempted and failed", distinct from "absent".
    required_missing -- the subset of `require` that ended up in fetch_errors,
                        surfaced prominently to the caller (still exit-zero).
    """
    record: dict[str, Any]
    fetch_errors: dict[str, Exception] = field(default_factory=dict)
    required_missing: list[str] = field(default_factory=list)


def get(repo, pr_id, config, transport, require=None):
    """Deep fetch → FetchResult{record, fetch_errors, required_missing}.

    Missing non-core resource → fetch_errors entry + stderr warning, exit-zero
    (returns a result, does not raise). PR-not-found — metadata itself fails —
    propagates the transport's exception, writing nothing. `require` lists
    resources whose absence is warned prominently (still exit-zero).
    """
    require = list(require or [])

    # ── CORE: metadata. A failure here is fatal — let it propagate so the
    #    caller signals non-zero and nothing is written. We deliberately do NOT
    #    wrap it: PR-not-found should surface as the transport's own exception.
    metadata = transport.fetch(CORE)

    record: dict[str, Any] = {CORE: metadata}
    fetch_errors: dict[str, Exception] = {}

    # ── non-core: record each failure, keep going, stay exit-zero. ───────────
    for name in NON_CORE:
        try:
            record[name] = transport.fetch(name)
        except Exception as exc:  # non-core failure is data-quality, not fatal
            fetch_errors[name] = exc
            print(f"fetch {repo}#{pr_id}: could not fetch {name!r} "
                  f"({type(exc).__name__}: {exc}) — recorded in fetch_errors, "
                  f"continuing", file=sys.stderr)

    # ── --require: loud warning for required resources that failed; the record
    #    is still returned (exit-zero) — --require changes prominence, not fate.
    required_missing = [r for r in require if r in fetch_errors]
    if required_missing:
        print(f"fetch {repo}#{pr_id}: REQUIRED resource(s) missing: "
              f"{', '.join(required_missing)} — record is incomplete; refetch or "
              f"drop them from --require", file=sys.stderr)

    return FetchResult(record=record, fetch_errors=fetch_errors,
                       required_missing=required_missing)
