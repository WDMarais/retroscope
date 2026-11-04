"""§10 Strip command.

Forge-agnostic, operates on the forge-neutral record. Named presets (blind_review, …)
with per-field override. Blind-review keeps the description, PR-level + inline comments
(with path/anchor), and — by DEFAULT — author names (contextual value); strips metadata
identity fields, approval events, timestamps, diffstat detail. `--strip-authors` drops
names too. Bot comments are excluded in EVERY profile.
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope import strip

from _builders import neutral_record, comment, approval, push, state_change, at

pytestmark = pytest.mark.strip


def rec(**over):
    return ForgeRecord.model_validate(neutral_record(**over))


def review_record():
    return rec(
        comments=[comment(1, "Alice", at(hours=1), content="nit: rename this",
                          is_inline=True, path="foo.py"),
                  comment(2, "Bob", at(hours=2), content="overall LGTM"),
                  comment(3, "ci[bot]", at(minutes=5), content="build passed", is_bot=True)],
        activity=[push("j.doe", at(0)), approval("Alice", at(hours=3)),
                  state_change("MERGED", at(hours=4))])


# ── blind-review keeps names by default ─────────────────────────────────────
def test_blind_review_keeps_authors_by_default():
    out = strip.strip_record(review_record(), profile="blind_review")
    inline = next(c for c in out["comments"] if c.get("is_inline"))
    assert inline["author"] == "Alice"               # name kept for contextual upweighting
    assert inline["path"] == "foo.py"
    assert inline["content"] == "nit: rename this"


def test_blind_review_strips_timing_and_approvals():
    out = strip.strip_record(review_record(), profile="blind_review")
    assert "activity" not in out or out.get("activity") in (None, [])
    for c in out["comments"]:
        assert "created_on" not in c                  # timestamps stripped
    assert "diffstat" not in out or not out.get("diffstat")


# ── --strip-authors → true blind ────────────────────────────────────────────
def test_strip_authors_removes_names():
    out = strip.strip_record(review_record(), profile="blind_review", strip_authors=True)
    for c in out["comments"]:
        assert "author" not in c or c["author"] is None
        assert "content" in c                        # content still present


# ── bot comments excluded in every profile ──────────────────────────────────
@pytest.mark.parametrize("profile", ["blind_review", {"keep": ["comments.content"]}])
def test_bot_comments_excluded_regardless_of_profile(profile):
    out = strip.strip_record(review_record(), profile=profile)
    contents = [c.get("content") for c in out["comments"]]
    assert "build passed" not in contents            # the ci[bot] comment is gone


# ── custom profile keeps only named fields ──────────────────────────────────
def test_custom_profile_keeps_only_listed_fields():
    out = strip.strip_record(review_record(),
                             profile={"keep": ["description", "comments.content",
                                               "comments.path"]})
    c = out["comments"][0]
    assert set(c.keys()) <= {"content", "path"}      # nothing beyond the keep-list
    assert "author" not in c
    assert "created_on" not in c


# === SPEC GAPS ===
# The exact key set surviving blind_review is asserted by exclusion (no created_on, no
# activity, no diffstat) rather than a closed allow-list — the spec names keep/strip
# categories, not a field-by-field manifest. The `description` field is referenced by
# the custom-profile keep-list but neutral_record has no description field yet; flagged
# — §1a record shape may need an explicit PR description/body field for strip to keep.
