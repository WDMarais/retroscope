"""§12 Mode A — deep single-PR fetch (`get`) + failure escalation.

`get` returns the full forge-neutral record + forge enrichment, NO strip. Failure
escalation is CONSUMER-level: metadata-succeeds → exit-zero, missing non-core resources
recorded in `fetch_errors` (+ stderr warning). `--require` makes the warning prominent
but does NOT change exit behaviour. PR-not-found (metadata itself fails) → signals
non-zero, nothing written. Inline-comment anchors land in the FORGE enrichment block,
never in the neutral shape (GitHub diff_position / Bitbucket from_line/to_line).

`transport` is an injected fake so escalation is testable without a live forge (flagged).
"""

import pytest

from retroscope import fetch
from retroscope.backends import github, bitbucket

from _builders import at

pytestmark = pytest.mark.get_fetch


class FakeTransport:
    """Resolves named resources; a resource whose value is an Exception 'fails'."""
    def __init__(self, resources):
        self._r = resources

    def fetch(self, resource):
        v = self._r.get(resource, KeyError(resource))
        if isinstance(v, Exception):
            raise v
        return v


def transport(**resources):
    return FakeTransport(resources)


# ── metadata succeeds, a resource fails → exit-zero + fetch_errors ──────────
def test_partial_record_records_fetch_error_and_exits_zero():
    t = transport(metadata={"id": "123", "state": "OPEN"},
                  activity=[], diffstat={},
                  comments=TimeoutError("timeout"))
    out = fetch.get("myrepo", "123", config={}, transport=t)
    assert out.record is not None                     # metadata + activity + diffstat present
    assert out.fetch_errors["comments"]               # the timeout is recorded, not raised
    assert "comments" in out.fetch_errors


# ── PR not found (metadata fails) → non-zero, nothing written ───────────────
def test_pr_not_found_signals_and_writes_nothing():
    t = transport(metadata=LookupError("PR 999 not found in myrepo"))
    with pytest.raises(LookupError):
        fetch.get("myrepo", "999", config={}, transport=t)


# ── --require makes the warning prominent but stays exit-zero ───────────────
def test_require_flags_prominently_but_does_not_fail():
    t = transport(metadata={"id": "123", "state": "OPEN"}, activity=[], diffstat={},
                  comments=TimeoutError("timeout"))
    out = fetch.get("myrepo", "123", config={}, transport=t, require=["comments"])
    assert out.record is not None                     # still returns a record (exit-zero)
    assert out.fetch_errors["comments"]
    assert out.required_missing == ["comments"]        # surfaced as prominent, not fatal


# ── inline-comment anchoring: forge specifics stay in enrichment ────────────
# Object contract (addendum R3): to_record returns a ForgeRecord, so comments are
# Comment objects (attribute access) and the forge anchor lives in
# rec.enrichment["<forge>"]["comments"] — a list of {id, ...forge fields}, looked
# up by comment id. The neutral Comment never carries the forge-specific fields.
def test_github_inline_anchor_in_enrichment_block():
    r = github.to_record(_gh_raw_with_inline())
    c = _find_inline(r)
    assert c.path == "auth.py" and c.is_inline is True
    assert c.content == "nit: rename this"
    assert not hasattr(c, "diff_position")             # forge specifics NOT in neutral shape
    anchor = _anchor(r, "github", c.id)
    assert anchor["diff_position"] == 13
    assert anchor["commit_id"] == "abc123"


def test_bitbucket_inline_anchor_in_enrichment_block():
    r = bitbucket.to_record(_bb_raw_with_inline())
    c = _find_inline(r)
    assert c.path == "auth.py" and c.is_inline is True
    anchor = _anchor(r, "bitbucket", c.id)
    assert anchor["from_line"] == 45
    assert anchor["to_line"] == 49


def test_pr_level_comment_has_no_anchor_or_enrichment():
    r = github.to_record(_gh_raw_with_pr_level())
    c = next(c for c in r.comments if not c.is_inline)
    assert c.path is None
    assert c.content == "overall LGTM"
    # no enrichment anchor block for a PR-level comment
    anchors = r.enrichment.get("github", {}).get("comments", [])
    assert not any(e["id"] == c.id for e in anchors)


# ── raw-payload fixtures + helpers ──────────────────────────────────────────
def _find_inline(record):
    return next(c for c in record.comments if c.is_inline)


def _anchor(record, forge, comment_id):
    """The forge enrichment entry for one comment (list keyed by id, per backend)."""
    return next(e for e in record.enrichment[forge]["comments"] if e["id"] == comment_id)


def _gh_raw_with_inline():
    return {"number": 123, "state": "open", "created_at": at(0),
            "user": {"login": "j.doe", "type": "User"},
            "review_comments": [{"id": 1, "path": "auth.py", "body": "nit: rename this",
                                 "created_at": at(hours=2), "updated_at": at(hours=2),
                                 "position": 13, "commit_id": "abc123",
                                 "in_reply_to_id": None,
                                 "user": {"login": "Alice", "type": "User"}}],
            "issue_comments": [], "commits": [], "reviews": []}


def _gh_raw_with_pr_level():
    return {"number": 123, "state": "open", "created_at": at(0),
            "user": {"login": "j.doe", "type": "User"},
            "review_comments": [],
            "issue_comments": [{"id": 2, "body": "overall LGTM",
                                "created_at": at(hours=1), "updated_at": at(hours=1),
                                "in_reply_to_id": None,
                                "user": {"login": "Bob", "type": "User"}}],
            "commits": [], "reviews": []}


def _bb_raw_with_inline():
    return {"id": 123, "state": "OPEN", "created_on": at(0),
            "author": {"display_name": "j.doe", "account_id": "j.doe"},
            "comments": [{"id": 1, "content": {"raw": "nit: rename this"},
                          "created_on": at(hours=2), "updated_on": at(hours=2),
                          "inline": {"path": "auth.py", "from": 45, "to": 49},
                          "parent": None, "pending": False, "deleted": False,
                          "user": {"display_name": "Alice", "account_id": "u-alice"}}],
            "activity": [], "reviewers": [], "diffstat": []}


# === SPEC GAPS ===
# The transport SEAM (transport.fetch(resource) resolving named resources, an Exception
# value meaning failure) is invented by this harness. Spec pins escalation BEHAVIOUR, not
# the transport interface — flagged for architecture-proposer.
# `get`'s return shape (out.record / out.fetch_errors / out.required_missing) is invented;
# spec shows a JSON blob with fetch_errors but not the in-memory object contract.
# Attachment-fetch (--fetch-attachments per-attachment 403) and the metrics-hard-fail case
# are named in §12 but live in other layers (fetch attachments / metrics ingest); not
# exercised here — the metrics hard-fail belongs with §1/§2 ingest, flagged as uncovered.
