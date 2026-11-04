"""§16 Misinference flags.

A fixed-but-extensible set emitted as `warnings[]` on the aggregate. Each warning is
`{code, stat, message, check:[field,...]}`. These fire when a single-field stat is
commonly misread — they travel WITH the data (not to stderr), so a downstream reader
sees the caveat beside the number.

Default flags: TAIL_HEAVY, LOW_N, HIGH_CENSORED, LOW_APPROVAL_COVERAGE, BOT_DOMINATES,
SIZE_BAND_COLLAPSE, NO_CADENCE. User rules follow {code, condition, message, check}.
"""

import pytest

from retroscope import aggregate as agg

pytestmark = pytest.mark.misinference


class _NS:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def codes(warnings):
    return {w.code for w in warnings}


# ── warning shape ───────────────────────────────────────────────────────────
def test_warning_carries_code_stat_message_check():
    a = _NS(distributions={"service_hours": _NS(median=10.0, mean=30.0, n=40,
                                                tail_dominance_flag=True)},
            state_distribution={"MERGED": 40}, approval_coverage=1.0,
            bot_comment_fraction=0.0, size_band_distribution={"small": 20, "large": 20},
            cadence_configured=True, censored_fraction={})
    w = next(w for w in agg.flag_misinferences(a) if w.code == "TAIL_HEAVY")
    assert w.stat == "service_hours"
    assert "median" in w.message.lower() or "tail" in w.message.lower()
    assert "service_hours" in w.check or w.check                # names the field(s) to check


# ── each default flag fires on its trigger ──────────────────────────────────
def test_tail_heavy_when_mean_over_twice_median():
    a = _NS(distributions={"q": _NS(median=10.0, mean=25.0, n=40, tail_dominance_flag=True)},
            state_distribution={"MERGED": 40}, approval_coverage=1.0,
            bot_comment_fraction=0.0, size_band_distribution={"a": 20, "b": 20},
            cadence_configured=True, censored_fraction={})
    assert "TAIL_HEAVY" in codes(agg.flag_misinferences(a))


def test_low_n_when_sample_small():
    a = _NS(distributions={"q": _NS(median=10.0, mean=11.0, n=8, tail_dominance_flag=False)},
            state_distribution={"MERGED": 8}, approval_coverage=1.0,
            bot_comment_fraction=0.0, size_band_distribution={"a": 4, "b": 4},
            cadence_configured=True, censored_fraction={})
    assert "LOW_N" in codes(agg.flag_misinferences(a))         # n<10


def test_high_censored_when_many_open():
    a = _NS(distributions={"service_hours": _NS(median=10.0, mean=11.0, n=40,
                                                tail_dominance_flag=False)},
            state_distribution={"MERGED": 26, "OPEN": 14}, approval_coverage=1.0,
            bot_comment_fraction=0.0, size_band_distribution={"a": 20, "b": 20},
            cadence_configured=True, censored_fraction={"service_hours": 0.35})  # >30%
    assert "HIGH_CENSORED" in codes(agg.flag_misinferences(a))


def test_low_approval_coverage():
    a = _NS(distributions={"q": _NS(median=10.0, mean=11.0, n=40, tail_dominance_flag=False)},
            state_distribution={"MERGED": 40}, approval_coverage=0.55,             # <70%
            bot_comment_fraction=0.0, size_band_distribution={"a": 20, "b": 20},
            cadence_configured=True, censored_fraction={})
    assert "LOW_APPROVAL_COVERAGE" in codes(agg.flag_misinferences(a))


def test_bot_dominates_when_bots_over_half():
    a = _NS(distributions={"q": _NS(median=10.0, mean=11.0, n=40, tail_dominance_flag=False)},
            state_distribution={"MERGED": 40}, approval_coverage=1.0,
            bot_comment_fraction=0.6,                                              # >50%
            size_band_distribution={"a": 20, "b": 20},
            cadence_configured=True, censored_fraction={})
    assert "BOT_DOMINATES" in codes(agg.flag_misinferences(a))


def test_size_band_collapse_when_all_one_band():
    a = _NS(distributions={"q": _NS(median=10.0, mean=11.0, n=40, tail_dominance_flag=False)},
            state_distribution={"MERGED": 40}, approval_coverage=1.0,
            bot_comment_fraction=0.0, size_band_distribution={"small": 40},        # one band
            cadence_configured=True, censored_fraction={})
    assert "SIZE_BAND_COLLAPSE" in codes(agg.flag_misinferences(a))


def test_no_cadence_when_release_wait_without_cadence():
    a = _NS(distributions={"release_wait_hours": _NS(median=10.0, mean=11.0, n=40,
                                                     tail_dominance_flag=False)},
            state_distribution={"MERGED": 40}, approval_coverage=1.0,
            bot_comment_fraction=0.0, size_band_distribution={"a": 20, "b": 20},
            cadence_configured=False, censored_fraction={})                        # release_wait but no cadence
    assert "NO_CADENCE" in codes(agg.flag_misinferences(a))


def test_no_cadence_quiet_when_release_wait_has_no_observations():
    """§16: NO_CADENCE is about a release_wait that is REPORTED. The distribution
    keeps a key with n=0 when nothing reached release; that reports nothing."""
    a = _NS(distributions={"q": _NS(median=10.0, mean=11.0, n=40, tail_dominance_flag=False),
                           "release_wait_hours": _NS(median=None, mean=None, n=0,
                                                     tail_dominance_flag=False)},
            state_distribution={"OPEN": 40}, approval_coverage=None,
            bot_comment_fraction=0.0, size_band_distribution={"a": 20, "b": 20},
            cadence_configured=False, censored_fraction={})
    assert "NO_CADENCE" not in codes(agg.flag_misinferences(a))


def test_low_n_ignores_empty_distributions():
    """n=0 is no data, not an unstable sample; LOW_N would fade the bucket as 'n<10'."""
    a = _NS(distributions={"q": _NS(median=10.0, mean=11.0, n=40, tail_dominance_flag=False),
                           "release_wait_hours": _NS(median=None, mean=None, n=0,
                                                     tail_dominance_flag=False)},
            state_distribution={"OPEN": 40}, approval_coverage=None,
            bot_comment_fraction=0.0, size_band_distribution={"a": 20, "b": 20},
            cadence_configured=True, censored_fraction={})
    assert "LOW_N" not in codes(agg.flag_misinferences(a))


def test_low_n_checks_only_the_small_nonempty_stats():
    a = _NS(distributions={"small": _NS(median=10.0, mean=11.0, n=5, tail_dominance_flag=False),
                           "empty": _NS(median=None, mean=None, n=0, tail_dominance_flag=False),
                           "big": _NS(median=10.0, mean=11.0, n=40, tail_dominance_flag=False)},
            state_distribution={"MERGED": 40}, approval_coverage=1.0,
            bot_comment_fraction=0.0, size_band_distribution={"a": 20, "b": 20},
            cadence_configured=True, censored_fraction={})
    [w] = [w for w in agg.flag_misinferences(a) if w.code == "LOW_N"]
    assert w.check == ["small"] and w.stat == "small"


# ── quiet when nothing is misread-prone ─────────────────────────────────────
def test_no_warnings_on_clean_aggregate():
    a = _NS(distributions={"q": _NS(median=10.0, mean=11.0, n=40, tail_dominance_flag=False)},
            state_distribution={"MERGED": 40}, approval_coverage=1.0,
            bot_comment_fraction=0.1, size_band_distribution={"a": 20, "b": 20},
            cadence_configured=True, censored_fraction={})
    assert agg.flag_misinferences(a) == []


# ── user-defined rules ──────────────────────────────────────────────────────
def test_user_defined_rule_same_shape():
    a = _NS(distributions={"q": _NS(median=200.0, mean=210.0, n=40, tail_dominance_flag=False)},
            state_distribution={"MERGED": 40}, approval_coverage=1.0,
            bot_comment_fraction=0.0, size_band_distribution={"a": 20, "b": 20},
            cadence_configured=True, censored_fraction={})
    rule = {"code": "SLOW_TEAM", "condition": lambda agg_: agg_.distributions["q"].median > 168,
            "message": "median review latency over a week", "check": ["q"]}
    w = next(w for w in agg.flag_misinferences(a, rules=[rule]) if w.code == "SLOW_TEAM")
    assert w.check == ["q"]


# === SPEC GAPS ===
# The aggregate FIELDS the flags read (bot_comment_fraction, censored_fraction per stat,
# size_band_distribution, cadence_configured) are named by this harness from the flag
# definitions — the spec lists the flags and thresholds but not the exact aggregate keys
# they inspect. Flagged so architecture-proposer aligns the aggregate schema with what the
# flag pass needs. The _NS doubles stand in for AggregateMetrics.
# user-rule `condition` as a callable is one plausible encoding; §16 shows {code, condition,
# message, check} without pinning whether condition is an expression string or a predicate.
