"""Identity: canonical person, layered bot resolution, anonymisation projection.

`is_bot` is baked ONCE at ingestion (§1c) and metrics never re-derive it. The
layering (§2h), highest priority first:

  force_human (wins over every other signal) → force_bot → forge account type
  "Bot" → default name pattern → default False.

Default name patterns are deliberately narrow ("[bot]" suffix only) so a human
display name like "CI Runner" is never a false positive.
"""

from __future__ import annotations

import copy
import hashlib

from retroscope.config import load_config
from retroscope.records import Person

# Default name pattern (§2h): the case-insensitive substring "bot" — covers
# forge-native "[bot]" logins AND names like "dependabot". This is deliberately
# BROAD: a human display name that contains "bot" (e.g. "Robotic Tim") is flagged
# and must be rescued via force_human, which §2h makes the highest-priority
# override for exactly this reason. (Narrower literals like "[bot]" would miss
# "dependabot"; the spec chose breadth + a force_human escape hatch.)
DEFAULT_BOT_NAMES = ["bot"]


def _account_name(account) -> str:
    """Best-effort display handle from a raw forge account dict."""
    if account is None:
        return ""
    return (account.get("login")
            or account.get("display_name")
            or account.get("name")
            or account.get("id")
            or "")


def _account_key(account) -> str:
    """The STABLE identity key (§1d): Bitbucket account_id, else GitHub login, else id.

    This is the account handle that does NOT vary spelling-to-spelling — never the
    display_name, which is exactly the varying token §1d collapses.
    """
    if account is None:
        return ""
    return (account.get("account_id")
            or account.get("login")
            or account.get("id")
            or "")


def _display_spelling(account) -> str:
    """A human-readable spelling for `name` (display_name preferred, then login/name)."""
    if account is None:
        return ""
    return (account.get("display_name")
            or account.get("login")
            or account.get("name")
            or "")


def is_bot(account, config) -> bool:
    """Layered bot detection (§2h). `account` is a raw forge account dict."""
    config = load_config(config)
    name = _account_name(account)
    lname = name.lower()

    force_human = [n.lower() for n in config.bots.force_human]
    force_bot = [n.lower() for n in config.bots.force_bot]

    if any(h in lname for h in force_human):
        return False                       # override wins over every other signal
    if any(b in lname for b in force_bot):
        return True
    if (account or {}).get("type") in ("Bot", "app_user"):   # GitHub, Bitbucket (§2h)
        return True
    if any(pat.lower() in lname for pat in DEFAULT_BOT_NAMES):
        return True
    return False


def resolve_person(*accounts, config=None):
    """Collapse the many raw spellings of one human (§1d) to one canonical identity.

    `id` is the STABLE ACCOUNT KEY (GitHub login / Bitbucket account_id) — never the
    display_name, which is the varying spelling §1d exists to collapse. Every reference
    that shares an account key therefore resolves to a SINGLE `Person.id`, so the four
    shapes §1d enumerates (author / reviewer / comment user / activity actor) never fan
    out into distinct people. `name` carries the first readable display spelling seen;
    `is_bot` is baked once via `is_bot` (§1c), never re-derived downstream.

    Multiple accounts may be passed (the differing spellings of one person); the first
    non-empty account supplies the key and bot signal, and the first non-empty display
    spelling supplies `name`.
    """
    accounts = [a for a in accounts if a]
    if not accounts:
        return Person(id="", name=None, is_bot=False)
    primary = accounts[0]
    name = next((_display_spelling(a) for a in accounts if _display_spelling(a)), None)
    return Person(id=_account_key(primary), name=name, is_bot=is_bot(primary, config))


def anonymise(rows, config, tier=1, run_salt=None):
    """Project canonical identities to opaque codes (§14). Read-time projection.

    Each row identifies its person under `"orig"` or `"person"` (the raw display
    handle) and may carry `"is_bot"`; the returned rows echo the resolved handle
    back as `"orig"` and carry an added `code`. Codes are:

      * stable WITHIN a run — the same person maps to one code across every PR
        in the batch (memoised first-seen assignment);
      * NOT stable across runs — `run_salt` is folded into the code, so a
        different salt reassigns codes and defeats cross-run correlation;
      * namespaced — humans get R-codes, bots get B-codes, never intermixed.

    `tier` selects how much identity survives the projection; only the default
    full-projection tier is exercised by the current spec, so it is accepted and
    carried but does not branch here yet.
    """
    # Per-run salt token folded into every code: empty when unsalted (stable,
    # readable R1/B1…), a short digest otherwise so codes differ run-to-run
    # while staying stable and disjoint within the one run.
    salt_tag = ""
    if run_salt is not None:
        salt_tag = hashlib.sha1(str(run_salt).encode()).hexdigest()[:6]

    counters = {"R": 0, "B": 0}
    mapping: dict[tuple[str, str], str] = {}
    out = []
    for row in rows:
        orig = row.get("orig", row.get("person"))   # accept either input key
        ns = "B" if row.get("is_bot") else "R"       # separate namespace per §14
        key = (ns, orig)
        if key not in mapping:
            counters[ns] += 1
            mapping[key] = f"{ns}{salt_tag}{counters[ns]}"
        out.append({**row, "orig": orig, "code": mapping[key]})
    return out


# §14a: where a person sits in a dumped AggregateMetrics — (list, field) pairs.
# A new identity-bearing field must be added here; test_anonymisation's leak test
# walks the whole payload, so a missed one fails loudly rather than leaking quietly.
_ROLLUPS = (("by_reviewer", "id"), ("by_author", "id"), ("bot_engagement", "id"))
_RELATIONAL = (("seeder_feeder", ("person",)), ("head_to_head", ("a", "b")),
               ("scrutiny", ("reviewer", "target_author")))


def code_output(payload, salt):
    """Project a dumped AggregateMetrics to per-run codes (§14a); returns a copy.

    Codes are numbered in an order drawn from `salt` (the caller passes a fresh
    random one per run), so R1 says nothing about first appearance, name or rank;
    person-keyed lists are then re-sorted by code so row order doesn't leak either.
    """
    out = copy.deepcopy(payload)
    is_bot = {}
    for field, key in _ROLLUPS:
        for row in out.get(field, []):
            is_bot[row[key]] = is_bot.get(row[key], False) or row.get("is_bot", False)
    for pr in out.get("prs", []):
        for bot in pr.get("bot_comment_counts") or {}:
            is_bot[bot] = True
        for pid in [pr["author"]] + [w["reviewer"] for w in pr.get("reviewer_windows", [])]:
            is_bot.setdefault(pid, False)
    for field, keys in _RELATIONAL:
        for row in out.get(field, []):
            for k in keys:
                is_bot.setdefault(row[k], False)

    salted = lambda pid: hashlib.sha256(f"{salt}\0{pid}".encode()).hexdigest()
    rows = [{"orig": pid, "is_bot": is_bot[pid]} for pid in sorted(is_bot, key=salted)]
    code = {r["orig"]: r["code"] for r in anonymise(rows, None)}

    order = lambda c: (c[0], int(c[1:]))
    for field, key in _ROLLUPS:
        for row in out.get(field, []):
            row[key] = code[row[key]]
        out[field] = sorted(out.get(field, []), key=lambda r: order(r[key]))
    for pr in out.get("prs", []):
        pr["author"] = code[pr["author"]]
        for w in pr.get("reviewer_windows", []):
            w["reviewer"] = code[w["reviewer"]]
        pr["bot_comment_counts"] = {code[b]: n for b, n in
                                    (pr.get("bot_comment_counts") or {}).items()}
    for field, keys in _RELATIONAL:
        for row in out.get(field, []):
            for k in keys:
                row[k] = code[row[k]]
        out[field] = sorted(out.get(field, []),
                            key=lambda r: tuple(order(r[k]) for k in keys))
    return out
