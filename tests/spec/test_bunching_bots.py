"""§17j: human review on bot-authored PRs, as its own section beside the main one.

`bot_prs` has the same shape as `human`, minus the author control. Never mixed into
the main series, never dropped; totals are the sum of the two.
"""

import pytest

from retroscope.bunching import compute_bunching

from _builders import approval, cfg, comment, push
from _bunching import (DAYS, NOT_BUILT, OCT_OCCURRENCES, SIG, WINDOW, pr, rc, row,
                       wait_row, z, zero_section)

pytestmark = [pytest.mark.bunching, pytest.mark.xfail(reason=NOT_BUILT, strict=True)]


def _bot_pr(pid, opened, **kw):
    return pr(pid, opened, author="renovate[bot]", author_is_bot=True, **kw)


def test_human_approval_on_bot_pr_goes_to_bot_section():
    rec = _bot_pr(1, z(5, 8), activity=[approval("rev", z(7))])
    block = compute_bunching([rec], WINDOW)
    assert row(block, "wed", "bot_prs")["reviewer"]["approval_events"] == 1
    assert block["human"]["weekdays"] == zero_section(OCT_OCCURRENCES)["weekdays"]


def test_bot_pr_review_rounds_carry_counts_and_effort():
    rec = _bot_pr(1, z(5, 8), comments=[
        rc("a1", z(5, 10)), rc("a2", z(5, 11)),
        rc("b1", z(6, 10)), rc("b2", z(6, 11)),
        rc("c1", z(7, 10)), rc("c2", z(7, 11)),
    ], activity=[push("renovate[bot]", z(5, 20), lines_added=SIG, is_bot=True),
                 push("renovate[bot]", z(6, 20), lines_added=SIG, is_bot=True)])
    block = compute_bunching([rec], WINDOW)
    rows = {d: row(block, d, "bot_prs")["reviewer"] for d in ("mon", "tue", "wed")}
    assert [(r["comments"], r["engagements"]) for r in rows.values()] == [(2, 1)] * 3
    effort = row(block, "mon", "bot_prs")["effort"]
    assert (effort["prs_touched"], effort["comments_per_pr"]) == (1, 2.0)
    assert effort["engagements_followed_through"] == 0       # bot pushes: not the author
                                                             # iterating (see SPEC GAPS)


def test_bot_pr_has_no_author_control():
    rec = _bot_pr(1, z(5, 8), comments=[rc("r", z(6)),
                                        comment("b", "renovate[bot]", z(7), is_bot=True)],
                  activity=[push("renovate[bot]", z(7, 12), lines_added=SIG, is_bot=True)])
    block = compute_bunching([rec], WINDOW)
    assert all(row(block, d, "bot_prs")["author"] is None for d in DAYS)
    assert all(row(block, d)["author"]["comments"] == 0 for d in DAYS)
    assert all(row(block, d)["author"]["pushes"] == 0 for d in DAYS)
    assert row(block, "wed", "bot_prs")["reviewer"]["comments"] == 0


def test_bot_pr_in_cohort_split_out_of_per_pr_measures():
    bot = _bot_pr(1, z(5, 9), state="MERGED", merged_on=z(6),
                  activity=[approval("rev", z(5, 11))])
    human = pr(2, z(5, 9), state="MERGED", merged_on=z(7), comments=[rc("c", z(6, 9))])
    block = compute_bunching([bot, human], WINDOW)
    assert block["bot_prs"]["approval_merge"]["approved_merged"] == 1
    assert block["bot_prs"]["approval_merge"]["prs"]["approved_merged"] == ["1"]
    assert block["human"]["approval_merge"]["unapproved_merged"] == 1
    assert block["human"]["approval_merge"]["approved_merged"] == 0
    assert block["bot_prs"]["first_engagements"]["mon"] == 1
    assert block["human"]["first_engagements"] == {
        d: (1 if d == "tue" else 0) for d in DAYS}
    assert wait_row(block, "mon", "bot_prs")["wait_p50_h"] == 2.0
    assert wait_row(block, "mon")["wait_p50_h"] == 24.0


def test_merges_of_bot_prs_counted_in_bot_section():
    bot = _bot_pr(1, z(5, 9), state="MERGED", merged_on=z(8))
    block = compute_bunching([bot], WINDOW)
    assert row(block, "thu", "bot_prs")["merges"] == 1
    assert row(block, "thu")["merges"] == 0


def test_no_bot_prs_gives_zero_bot_section():
    rec = pr(1, z(5, 9), comments=[rc("c", z(6))])
    assert compute_bunching([rec], WINDOW)["bot_prs"] == zero_section(OCT_OCCURRENCES,
                                                                      bot=True)


def test_force_bot_author_makes_a_bot_pr():
    rec = pr(1, z(5, 8), author="release-helper", activity=[approval("rev", z(7))])
    block = compute_bunching([rec], WINDOW, cfg(bots={"force_bot": ["release-helper"],
                                                      "force_human": []}))
    assert row(block, "wed", "bot_prs")["reviewer"]["approval_events"] == 1
    assert row(block, "wed")["reviewer"]["approval_events"] == 0


def test_totals_are_the_sum_of_sections():
    recs = [pr(1, z(5, 8), comments=[rc("a", z(6)), rc("b", z(6, 11))]),
            _bot_pr(2, z(5, 8), comments=[rc("c", z(6, 12))])]
    block = compute_bunching(recs, WINDOW)
    human, bot = row(block, "tue")["reviewer"], row(block, "tue", "bot_prs")["reviewer"]
    assert human["comments"] + bot["comments"] == 3
    assert human["share_of_comments"] == 1.0 and bot["share_of_comments"] == 1.0


# === SPEC GAPS ===
# test_bot_pr_review_rounds_carry_counts_and_effort: "3 rounds" on a Dependabot PR
#   needs reviewers re-armed between rounds, but 17j excludes the bot's own pushes.
#   Harness reading: a bot author's significant push still re-arms reviewers (the
#   §3 structure) and is excluded only from counts; follow-through reads 0 because
#   §17h follow-through is the author iterating and a bot push is not counted.
#   Whether follow-through on bot PRs should count the bot's pushes is open.
# test_bot_pr_has_no_author_control: "no author control row" read as `author: null`
#   on every bot_prs weekday row (the key kept for a stable shape).
# test_totals_are_the_sum_of_sections: each section's shares are over that section's
#   own total, read from "a separate series"; a combined share is not emitted.
# test_bot_pr_in_cohort_split_out_of_per_pr_measures: the bot section also carries
#   its own wait_by_opening_day (17k "their own rows block").
