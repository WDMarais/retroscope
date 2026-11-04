"""§2i Thread analysis. Threads reconstructed from parent_id.

thread = root + all descendants; turn = contiguous same-author block within a
thread. Signals: inter_turn_gaps, thread_depth, re_engagement_count,
author_context_comments. Bots, author self-replies, and author-context roots are
excluded from reviewer engagement. Turns sorted by timestamp before gap analysis.
"""

import pytest

from retroscope.records import ForgeRecord
from retroscope.metrics import threads

from _builders import neutral_record, comment, cfg, at

pytestmark = pytest.mark.thread_analysis


def rec(author="bob", comments=None, **over):
    # PR author defaults to 'bob' so 'alice' reads as the reviewer in these cases
    return ForgeRecord.model_validate(
        neutral_record(author=author, comments=comments or [], **over))


def test_basic_reconstruction():
    r = rec(author="alice", comments=[                       # alice is the PR author here
        comment(1, "alice", at(hours=1), parent_id=None),
        comment(2, "bob", at(hours=2), parent_id=1),         # reviewer reply
        comment(3, "alice", at(hours=3), parent_id=1),       # author re-engages (not reviewer)
    ])
    t = threads.analyze(r, cfg())
    assert t.thread_count == 1
    assert t.max_thread_depth == 2
    assert t.re_engagement_count == 0                        # alice is author, not reviewer


def test_reviewer_re_engagement_counted():
    r = rec(author="alice", comments=[
        comment(1, "alice", at(hours=1), parent_id=None),
        comment(2, "bob", at(hours=2), parent_id=1),
        comment(3, "alice", at(hours=3), parent_id=1),
        comment(4, "bob", at(hours=4), parent_id=1),         # bob returns after author reply
    ])
    t = threads.analyze(r, cfg())
    assert t.re_engagement_count == 1


def test_deep_thread_flagged():
    chain = [comment(1, "alice", at(hours=1), parent_id=None)]
    for i in range(2, 7):                                    # root + 5 nested replies
        chain.append(comment(i, "bob" if i % 2 else "carol", at(hours=i), parent_id=i - 1))
    t = threads.analyze(rec(author="alice", comments=chain), cfg())
    # 6 nodes in a linear chain → structural depth 6 (root = 1, per
    # test_basic_reconstruction's root+children == 2 convention)
    assert t.max_thread_depth == 6
    assert t.deep_thread is True                             # default threshold > 4


def test_author_context_comment_not_counted_as_engagement():
    r = rec(author="bob", comments=[
        comment(10, "bob", at(hours=1), parent_id=None,
                content="I did it because X"),               # author's own root = context
    ])
    t = threads.analyze(r, cfg())
    assert t.author_context_comments == 1
    assert t.non_author_comments == 0


def test_author_context_no_reviewer_reply_silence_is_reviewer_side():
    r = rec(author="bob", comments=[
        comment(10, "bob", at(hours=1), parent_id=None, content="primer 1"),
        comment(11, "bob", at(hours=2), parent_id=None, content="primer 2"),
        comment(12, "bob", at(hours=3), parent_id=None, content="primer 3"),
    ])
    t = threads.analyze(r, cfg())
    assert t.author_context_comments == 3
    assert t.non_author_comments == 0                        # → shape never_engaged, but…
    # …the distinction (author spoke, reviewers didn't) is preserved for display/MCP


def test_turns_sorted_by_timestamp_for_gaps():
    r = rec(author="alice", comments=[
        comment(2, "bob", at(hours=5), parent_id=1),         # out of order in the list
        comment(1, "alice", at(hours=1), parent_id=None),
    ])
    t = threads.analyze(r, cfg())
    assert t.inter_turn_gaps_hours == [4.0]                  # 01:00 → 05:00, computed in time order


def test_bot_reply_excluded_from_turns_but_depth_structural():
    r = rec(author="alice", comments=[
        comment(1, "alice", at(hours=1), parent_id=None),
        comment(2, "ci-bot", at(hours=2), parent_id=1, is_bot=True),
        comment(3, "bob", at(hours=3), parent_id=2),
    ])
    t = threads.analyze(r, cfg())
    assert t.max_thread_depth == 3                           # structural nesting counts the bot level
    assert t.non_author_comments == 1                        # only bob's human turn


def test_per_pr_thread_summary_shape():
    r = rec(author="alice", comments=[
        comment(1, "alice", at(hours=1), parent_id=None),
        comment(2, "bob", at(hours=2), parent_id=1),
    ])
    t = threads.analyze(r, cfg())
    for field in ("thread_count", "max_thread_depth", "mean_inter_turn_gap_hours",
                  "p90_inter_turn_gap_hours", "re_engagement_count",
                  "author_context_comments", "non_author_comments"):
        assert hasattr(t, field)


# === SPEC GAPS ===
# thread_depth of a self-reply chain (author replying to own root repeatedly):
# spec counts structural depth but the interaction with author self-replies being
# excluded from turns while still nesting is only implied — asserted via the bot
# case, not an author-self-reply case. Flag if it needs its own case.
