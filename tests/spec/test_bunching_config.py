"""§17a-17c: comment length bands, release day and project timezone.

Config shape is the harness's reading (see SPEC GAPS): `release_day` and `timezone`
are top-level keys because they describe the project (17l: a release_day is accepted
without --bunching); bunching's own thresholds sit under `bunching`.
"""

import pytest

from retroscope.bunching import compute_bunching, length_band
from retroscope.config import load_config

from _builders import cfg
from _bunching import DAYS, NOT_BUILT, WINDOW, pr, rc, row, z

pytestmark = pytest.mark.bunching


# ── 17a comment length ──────────────────────────────────────────────────────
@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
@pytest.mark.parametrize("length, band", [
    (12, "sparse"),        # "LGTM, thanks"
    (49, "sparse"),
    (50, "standard"),      # 50 <= length <= 5000
    (800, "standard"),
    (5000, "standard"),
    (5001, "verbose"),
    (6200, "verbose"),
])
def test_length_band_defaults(length, band):
    assert length_band(length) == band


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_length_band_thresholds_are_config():
    conf = cfg(bunching={"length_bands": {"sparse_below": 100, "verbose_above": 2000}})
    assert length_band(1500, conf) == "standard"
    assert length_band(99, conf) == "sparse"
    assert length_band(2001, conf) == "verbose"


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_length_counts_code_block_in_body():
    body = "p" * 300 + "\n```\n" + "t" * 4000 + "\n```\n"
    rec = pr(1, z(5, 8), comments=[rc("c1", z(6), content=body)])
    effort = row(compute_bunching([rec], WINDOW), "tue")["effort"]
    assert effort["length_median"] == len(body)          # ~4300, code included
    assert effort["length_bands"] == {"sparse": 0.0, "standard": 1.0, "verbose": 0.0}


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_length_counts_quoted_text():
    body = "> " + "q" * 1998 + "\n" + "o" * 40
    rec = pr(1, z(5, 8), comments=[rc("c1", z(6), content=body)])
    effort = row(compute_bunching([rec], WINDOW), "tue")["effort"]
    assert effort["length_median"] == len(body)          # ~2040, quote included


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_length_quartiles_and_band_shares_per_weekday():
    lengths = [10, 20, 100, 200, 6000]
    rec = pr(1, z(5, 8), comments=[rc(f"c{i}", z(6, 10, i), content="x" * n)
                                    for i, n in enumerate(lengths)])
    effort = row(compute_bunching([rec], WINDOW), "tue")["effort"]
    assert effort["length_median"] == 100
    assert effort["length_q1"] == 20
    assert effort["length_q3"] == 200
    assert effort["length_bands"] == {"sparse": 0.4, "standard": 0.4, "verbose": 0.2}


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_length_bands_follow_config_in_the_block():
    conf = cfg(bunching={"length_bands": {"sparse_below": 100, "verbose_above": 2000}})
    rec = pr(1, z(5, 8), comments=[rc("c1", z(6), content="x" * 1500)])
    effort = row(compute_bunching([rec], WINDOW, conf), "tue")["effort"]
    assert effort["length_bands"] == {"sparse": 0.0, "standard": 1.0, "verbose": 0.0}


# ── 17b release day ─────────────────────────────────────────────────────────
@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_no_release_day_is_source_none_and_no_offsets():
    block = compute_bunching([], WINDOW)
    assert block["release_day"] is None
    assert block["release_day_source"] == "none"
    assert all(r["release_offset"] is None for r in block["human"]["weekdays"])


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_release_day_relabels_rows_relative_to_release():
    block = compute_bunching([], WINDOW, cfg(release_day="thursday"))
    assert block["release_day"] == "thu"
    assert block["release_day_source"] == "config"
    offsets = {r["day"]: r["release_offset"] for r in block["human"]["weekdays"]}
    assert {d: offsets[d] for d in ["mon", "tue", "wed", "thu", "fri"]} == {
        "mon": "R-3", "tue": "R-2", "wed": "R-1", "thu": "R0", "fri": "R+1"}
    assert [r["day"] for r in block["human"]["weekdays"]] == DAYS   # same rows


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_release_day_is_taken_as_given():
    # merges land on Fridays; the configured Thursday still anchors R0
    recs = [pr(i, z(d - 2, 8), state="MERGED", merged_on=z(d, 15)) for i, d in
            enumerate([9, 16, 23], start=1)]
    block = compute_bunching(recs, WINDOW, cfg(release_day="thu"))
    assert block["release_day"] == "thu"
    assert block["release_day_source"] == "config"           # never "observed"
    assert row(block, "fri")["release_offset"] == "R+1"


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
@pytest.mark.parametrize("spelling", ["thu", "thurs", "Thursday", "THU", "thursday"])
def test_release_day_spellings_read_as_thursday(spelling):
    assert load_config(cfg(release_day=spelling)).release_day == "thu"


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
@pytest.mark.parametrize("spelling, day", [
    ("mon", "mon"), ("Monday", "mon"), ("tue", "tue"), ("wed", "wed"),
    ("fri", "fri"), ("sat", "sat"), ("Sunday", "sun"),
])
def test_release_day_other_weekdays(spelling, day):
    assert load_config(cfg(release_day=spelling)).release_day == day


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_release_day_invalid_refused_naming_valid_days():
    with pytest.raises(ValueError, match="(?is)monday.*sunday"):
        load_config(cfg(release_day="funday"))


# ── 17c project timezone ────────────────────────────────────────────────────
@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_timezone_default_utc():
    block = compute_bunching([], WINDOW)
    assert block["timezone"] == "UTC"
    assert block["timezone_source"] == "default"


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
@pytest.mark.parametrize("given, named", [
    ("Africa/Johannesburg", "Africa/Johannesburg"),
    ("UTC+2", "UTC+02:00"),
    ("+02:00", "UTC+02:00"),
    ("UTC-05:30", "UTC-05:30"),
])
def test_timezone_named_in_output(given, named):
    block = compute_bunching([], WINDOW, cfg(timezone=given))
    assert block["timezone"] == named
    assert block["timezone_source"] == "config"


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
@pytest.mark.parametrize("abbrev", ["SAST", "IST", "CET", "PST"])
def test_timezone_abbreviation_refused(abbrev):
    with pytest.raises(ValueError, match="(?i)IANA"):
        load_config(cfg(timezone=abbrev))


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_timezone_unknown_name_refused():
    with pytest.raises(ValueError, match="(?i)IANA"):
        load_config(cfg(timezone="Mars/Olympus_Mons"))


# ── 17a-17h thresholds under `bunching` ─────────────────────────────────────
@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_bunching_threshold_defaults():
    b = load_config({}).bunching
    assert (b.length_bands.sparse_below, b.length_bands.verbose_above) == (50, 5000)
    assert b.follow_through_days == 14                       # 17h
    assert b.seen_within_days == [1, 3]                      # 17k


@pytest.mark.xfail(reason=NOT_BUILT, strict=True)
def test_bunching_band_thresholds_inverted_refused():
    with pytest.raises(ValueError, match="sparse_below"):
        load_config(cfg(bunching={"length_bands": {"sparse_below": 3000,
                                                   "verbose_above": 2000}}))


# === SPEC GAPS ===
# config shape: the spec names `release_day`, `timezone` and the 17a band keys
#   ({sparse_below, verbose_above}) but not where they sit. Harness reading:
#   release_day and timezone top-level, thresholds under `bunching`
#   (length_bands, follow_through_days, seen_within_days).
# test_release_day_relabels_rows_relative_to_release: 17b gives R-3..R+1 for a
#   Thursday release; whether Sat/Sun read R+2/R+3 or R-5/R-4 is not specified.
# release_day normalised form: 17b says "read as thursday"; the harness expects the
#   3-letter row key ("thu") in config and output.
# test_length_band_defaults: 17a says "< 50" sparse and "> 5000" verbose; the
#   boundaries 50 and 5000 are read as standard.
# test_length_quartiles_and_band_shares_per_weekday: quartile method (inclusive vs
#   exclusive interpolation) unspecified; the 5-value fixture lands q1/q3 exactly
#   on elements under numpy's default (linear), so the test holds for it.
# test_timezone_unknown_name_refused, test_bunching_band_thresholds_inverted_refused:
#   not spelled out in 17c/17a; the harness reads "refused before any fetch" as
#   covering any invalid timezone and inverted band thresholds.
# test_timezone_named_in_output: output spelling for an IANA name (as given) and for
#   negative and half-hour offsets is the harness's reading of "UTC+02:00".
