"""§2h / §1c Bot / system-account identification (the is_bot predicate).

Layered, priority order: forge type → name pattern → force-bot → force-human
(overrides all) → default false. Ingestion bakes is_bot once (tested in
test_record_ingestion). Here the predicate itself is exercised as a unit; the
stats/display exclusion is in test_aggregation.py.
"""

import pytest

from retroscope import identity

from _builders import cfg

pytestmark = pytest.mark.bot_identification


def test_forge_type_bot():
    acct = {"login": "claude[bot]", "type": "Bot", "display_name": "claude[bot]"}
    assert identity.is_bot(acct, cfg()) is True


def test_name_pattern_substring():
    acct = {"display_name": "dependabot", "type": "User"}
    assert identity.is_bot(acct, cfg()) is True          # 'bot' substring, no forge type needed


def test_company_runner_not_bot_by_default():
    acct = {"display_name": "ci-pipeline-runner", "type": "User"}
    assert identity.is_bot(acct, cfg()) is False
    assert identity.is_bot(acct, cfg(bots={"force_bot": ["ci-pipeline-runner"],
                                           "force_human": []})) is True


def test_force_human_overrides_pattern():
    acct = {"display_name": "Robotic Tim", "type": "User"}          # 'bot' substring fires...
    assert identity.is_bot(acct, cfg()) is True
    assert identity.is_bot(acct, cfg(bots={"force_bot": [],
                                           "force_human": ["Robotic Tim"]})) is False


def test_force_human_overrides_forge_type():
    acct = {"login": "deploy-bot-marais", "type": "Bot"}
    assert identity.is_bot(acct, cfg(bots={"force_bot": [],
                                           "force_human": ["deploy-bot-marais"]})) is False


# === SPEC GAPS ===
# Name-pattern config surface: defaults are '[bot]' suffix + 'bot' substring
# (case-insensitive). Whether patterns are user-extensible as regex vs literal
# substrings is not pinned — assumed configurable substring list. Flagged.
