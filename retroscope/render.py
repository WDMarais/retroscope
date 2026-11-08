"""§7a static HTML report — one self-contained page over a saved run's tier-1 blocks.

Reads only the team-aggregate blocks (`_TIER1`); the per-person ones are never
touched, so a --named run renders exactly like a coded one. No scripts, no fetches,
inline CSS + SVG only. Every data value passes through `_esc`: lens labels come from
forge data (branch names) and config. Durations are read from the Kaplan–Meier
estimate and drawn on one shared log time axis so every chart compares by eye.
"""

from __future__ import annotations

import html
import math

from retroscope.config import DEFAULT_SIZE_BANDS
from retroscope.trend import TREND_STATS

_TIER1 = ("summary", "state_distribution", "survival", "censored_fraction", "by_lens",
          "shape_distribution", "size_band_distribution", "correlations", "longitudinal",
          "warnings")

# (stat, label, what it measures) — §2a latency buckets, in pipeline order
_STATS = (
    ("queue_hours", "First comment", "ready → first non-author comment"),
    ("time_to_approval_hours", "First approval", "ready → first approval"),
    ("active_review_hours", "Active review", "first comment → required approval"),
    ("release_wait_hours", "Release wait", "required approval → merge"),
    ("service_hours", "Service", "first comment → merge"),
    ("cycle_open_to_merge_hours", "Open → merge", "ready → merge, wall-clock"),
)
# DECLINED reads "Rejected": closed unmerged, by a person or a bot (§1h)
_STATES = (("MERGED", "Merged", "s1"), ("DECLINED", "Rejected", "s2"),
           ("OPEN", "Open", "s3"), ("DRAFT", "Draft", "s4"))
_SIZE_ORDER = ("trivial", "small", "medium", "large", "xl", "huge")

# shared log time axis: 6 minutes .. a year, in hours
_LO, _HI = 0.1, 24 * 365
_TICKS = ((1, "1h"), (24, "1d"), (168, "1w"), (720, "1mo"), (8760, "1y"))
_W, _H, _PAD = 220, 22, 6


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def _hours(h) -> str:
    if h is None:
        return "—"
    if h < 1:
        return f"{h * 60:.0f}m"
    if h < 48:
        return f"{h:.0f}h"
    days = h / 24
    return f"{days:.1f}d" if days < 100 else f"{days:.0f}d"


def _median(est) -> str:
    if not est or not est.get("n"):
        return "—"
    return _hours(est.get("median")) if est.get("median_reached") else "not reached"


def _p90(est) -> str:
    if not est or not est.get("n"):
        return "—"
    return _hours(est.get("p90")) if est.get("p90_reached") else "not reached"


def _x(h) -> float:
    h = min(max(h, _LO), _HI)
    span = math.log10(_HI) - math.log10(_LO)
    return _PAD + (_W - 2 * _PAD) * (math.log10(h) - math.log10(_LO)) / span


# ── SVG pieces ──────────────────────────────────────────────────────────────
def _grid(height) -> str:
    return "".join(f'<line class="grid" x1="{_x(h):.1f}" x2="{_x(h):.1f}" y1="0" '
                   f'y2="{height}"/>' for h, _ in _TICKS)


def _axis() -> str:
    labels = "".join(f'<text x="{_x(h):.1f}" y="12" text-anchor="middle">{t}</text>'
                     for h, t in _TICKS)
    return (f'<svg class="axis" viewBox="0 0 {_W} 16" width="{_W}" height="16" '
            f'aria-hidden="true">{labels}</svg>')


def _range(est, label="") -> str:
    """Median dot + a line out to p90 (open-ended to the axis edge when p90 is not
    reached). Nothing drawn when the median itself is not reached."""
    y = _H / 2
    body = _grid(_H)
    if est and est.get("n") and est.get("median_reached"):
        x0 = _x(est["median"])
        reached = est.get("p90_reached")
        x1 = _x(est["p90"]) if reached else _W - 1
        body += f'<line class="range" x1="{x0:.1f}" x2="{x1:.1f}" y1="{y}" y2="{y}"/>'
        if not reached:
            body += (f'<path class="range" d="M{x1 - 5:.1f},{y - 4} L{x1:.1f},{y} '
                     f'L{x1 - 5:.1f},{y + 4}" fill="none"/>')
        body += f'<circle class="dot" cx="{x0:.1f}" cy="{y}" r="4"/>'
    tip = (f"{label}: median {_median(est)}, p90 {_p90(est)}, "
           f"n={(est or {}).get('n', 0)}, {(est or {}).get('n_censored', 0)} still running")
    return (f'<svg viewBox="0 0 {_W} {_H}" width="{_W}" height="{_H}" role="img">'
            f'<title>{_esc(tip)}</title>{body}</svg>')


def _state_bar(states, width=160) -> str:
    total = sum(states.get(k, 0) for k, *_ in _STATES)
    if not total:
        return ""
    parts, x, gap = [], 0.0, 2
    shown = [(k, name, cls, states.get(k, 0)) for k, name, cls in _STATES if states.get(k)]
    for i, (k, name, cls, n) in enumerate(shown):
        w = width * n / total - (gap if i < len(shown) - 1 else 0)
        parts.append(f'<rect class="{cls}" x="{x:.1f}" y="3" width="{max(w, 1):.1f}" '
                     f'height="12" rx="2"><title>{name}: {n}</title></rect>')
        x += width * n / total
    return (f'<svg viewBox="0 0 {width} 18" width="{width}" height="18" role="img">'
            f'<title>{_esc(_state_text(states))}</title>{"".join(parts)}</svg>')


def _state_text(states) -> str:
    return " · ".join(f"{name} {states.get(k, 0)}" for k, name, _ in _STATES
                      if states.get(k))


def _band_ranges(manifest) -> dict:
    """Band name → its line range, from the run's own config (defaults if unset)."""
    bands = ((manifest or {}).get("config") or {}).get("size_bands") or DEFAULT_SIZE_BANDS
    out, lo = {}, 0
    for b in bands:
        top = b.get("max")
        out[b["name"]] = f"{lo:,}–{top:,}" if top is not None else f"{lo:,}+"
        lo = (top or 0) + 1
    return out


def _size_note(manifest) -> str:
    scale = " · ".join(f"{name} {rng}" for name, rng in _band_ranges(manifest).items())
    return (f'<p class="note">Size = lines added + removed across the whole diff, every '
            f'file included (translations and generated files count too): '
            f'{_esc(scale)}.</p>')


def _size_lenses(manifest) -> set:
    lenses = ((manifest or {}).get("config") or {}).get("lenses") or {}
    return {name for name, lens in lenses.items() if lens.get("value") == "size_band"}


def _bars(counts, order=None, subs=None) -> str:
    """Single-series horizontal bars with the value at the tip."""
    items = [(k, counts[k]) for k in order if k in counts] if order else \
        sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0])))
    items += [(k, v) for k, v in counts.items() if order and k not in order]
    top = max((v for _, v in items), default=0) or 1
    rows = []
    for name, n in items:
        w = max(160 * n / top, 2)
        sub = f'<div class="sub">{_esc(subs[name])} lines</div>' if name in (subs or {}) else ""
        rows.append(f'<tr><th scope="row">{_esc(name)}{sub}</th><td class="bar">'
                    f'<svg viewBox="0 0 200 18" width="200" height="18" role="img">'
                    f'<title>{_esc(name)}: {n}</title>'
                    f'<rect class="s1" x="0" y="3" width="{w:.1f}" height="12" rx="2"/>'
                    f'<text x="{w + 6:.1f}" y="13">{n}</text></svg></td></tr>')
    return f'<div class="scroll"><table class="bars">{"".join(rows)}</table></div>'


# ── sections ────────────────────────────────────────────────────────────────
def _header(data, manifest) -> str:
    label = (manifest or {}).get("label")
    title = f"Review report — {label}" if label else "Review report"
    facts = []
    if manifest:
        if manifest.get("slice"):                        # §7c: a served view names its filters
            facts.append(("Slice", manifest["slice"]))
        repos = ", ".join(manifest.get("cohort") or {})
        if repos:
            facts.append(("Repos", repos))
        created = (manifest.get("options") or {}).get("created")
        if created:
            facts.append(("Created", f"{created[0]} → {created[1]}"))
        snap = manifest.get("snapshot") or {}
        if snap.get("earliest"):
            facts.append(("Snapshot", f"{snap['earliest'][:10]} → {snap['latest'][:10]}"))
        ident = (manifest.get("options") or {}).get("identities")
        if ident:
            facts.append(("Identities", ident))
        if manifest.get("retroscope_commit"):
            facts.append(("retroscope", f"{manifest.get('command', 'run')} @ "
                                        f"{manifest['retroscope_commit'][:7]}"))
    dl = "".join(f"<div><dt>{_esc(k)}</dt><dd>{_esc(v)}</dd></div>" for k, v in facts)
    return f"<header><h1>{_esc(title)}</h1><dl class='facts'>{dl}</dl></header>"


def _overview(data) -> str:
    summary, states = data.get("summary") or {}, data.get("state_distribution") or {}
    tiles = [("PRs", summary.get("n_prs", 0), "")] + \
        [(name, states.get(k, 0), _rejected_split(summary) if k == "DECLINED" else "")
         for k, name, _ in _STATES]
    cov = summary.get("approval_coverage")
    if cov is not None:
        # 99.6% must not round up to a clean 100%
        tiles.append(("Merged with approval", "100%" if cov == 1 else f"{cov:.1%}", ""))
    maint = summary.get("maintainer_push_rate")
    if maint is not None:
        tiles.append(("Merged with a maintainer push", _pct(maint),
                      "someone other than the author pushed to it"))
    lost = summary.get("push_history_lost_rate")
    if lost:
        tiles.append(("Push history lost", _pct(lost),
                      "force-pushed, no CI runs to recover pushes from"))
    tile_html = "".join(f'<div class="tile"><div class="label">{_esc(k)}</div>'
                        f'<div class="value">{_esc(v)}</div>'
                        + (f'<div class="sub">{_esc(sub)}</div>' if sub else "")
                        + '</div>' for k, v, sub in tiles)
    legend = "".join(f'<span><i class="key {cls}"></i>{name}</span>'
                     for _, name, cls in _STATES)
    return (f'<section><h2>Cohort</h2><div class="tiles">{tile_html}</div>'
            f'<div class="statebar">{_state_bar(states, 480)}'
            f'<div class="legend">{legend}</div></div></section>')


def _rejected_split(summary) -> str:
    split = summary.get("rejected_by") or {}
    parts = [f"by a person {split.get('person', 0)}", f"by a bot {split.get('bot', 0)}"]
    if split.get("unknown"):
        parts.append(f"closer unknown {split['unknown']}")
    return " · ".join(parts) if split else ""


def _latency(data) -> str:
    survival = data.get("survival") or {}
    rows = []
    for stat, label, what in _STATS:
        est = survival.get(stat) or {}
        rows.append(f'<tr><th scope="row">{label}<div class="sub">{what}</div></th>'
                    f'<td class="num">{_median(est)}</td><td class="num">{_p90(est)}</td>'
                    f'<td class="num">{est.get("n", 0)}</td>'
                    f'<td class="num">{est.get("n_censored", 0)}</td>'
                    f'<td class="plot">{_range(est, label)}</td></tr>')
    return (f'<section><h2>Where the time goes</h2>'
            f'<p class="note">Kaplan–Meier estimates: PRs still waiting count as '
            f'“at least this long” instead of being dropped. Dot = median, line = out '
            f'to p90; an arrow means p90 is not reached yet.</p>'
            f'<div class="scroll"><table><thead><tr><th></th><th>Median</th><th>p90</th>'
            f'<th>n</th><th>Still running</th><th class="plot">{_axis()}</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></section>')


def _created_trend(trend) -> str:
    """§7d: medians per created period, every clock cut at the same horizon."""
    if not trend or not trend.get("rows"):
        return ""
    period, days = trend["period"], trend["horizon_days"]

    def cell(est):
        if not est or not est.get("n"):
            return "—"
        return _hours(est.get("median")) if est.get("median_reached") \
            else f"not within {days}d"

    rows = []
    for r in trend["rows"]:
        tag = "".join(f'<div class="sub">{flag}</div>' for flag, on in
                      (("partial", r.get("partial")), ("incomplete", not r["complete"])) if on)
        cells = "".join(f'<td class="num">{cell(r["stats"].get(stat))}</td>'
                        for stat, _ in TREND_STATS)
        low = ' class="low"' if r["low_n"] else ""
        rows.append(f'<tr{low}>'
                    f'<th scope="row">{_esc(r["period"])}{tag}</th>'
                    f'<td class="num">{r["n"]}</td>{cells}</tr>')
    heads = "".join(f"<th>{label}</th>" for _, label in TREND_STATS)
    return (f'<section><h2>By created {_esc(period)}</h2>'
            f'<p class="note">Medians per {_esc(period)} the PRs were created in. Every '
            f'clock is cut at {days} days after it starts, so each {_esc(period)} gets '
            f'the same time to finish: a median past that reads “not within {days}d”. '
            f'“Incomplete” {_esc(period)}s are younger than {days} days at the snapshot; '
            f'“partial” ones are cut by the created window, so hold only some of their PRs; '
            f'faded rows have fewer than 10 PRs.</p>'
            f'<div class="scroll"><table><thead><tr><th>{_esc(period.capitalize())} of</th>'
            f'<th>n</th>{heads}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
            f'</section>')

def _is_low_n(bucket) -> bool:
    return any((w.get("code") if isinstance(w, dict) else w) == "LOW_N"
               for w in bucket.get("warnings") or [])


def _lens(name, buckets, note="", subs=None) -> str:
    ordered = sorted(buckets.items(),
                     key=lambda kv: (-(kv[1].get("summary") or {}).get("n_prs", 0),
                                     str(kv[0])))
    rows = []
    for label, b in ordered:
        n = (b.get("summary") or {}).get("n_prs", 0)
        low = _is_low_n(b)
        surv = b.get("survival") or {}
        badge = ' <span class="badge">n&lt;10</span>' if low else ""
        sub = f'<div class="sub">{_esc(subs[label])} lines</div>' if label in (subs or {}) else ""
        rows.append(
            f'<tr class="{"low" if low else ""}"><th scope="row">{_esc(label)}{sub}</th>'
            f'<td class="num">{n}{badge}</td>'
            f'<td>{_state_bar(b.get("state_distribution") or {})}'
            f'<div class="sub">{_esc(_state_text(b.get("state_distribution") or {}))}</div></td>'
            f'<td class="num">{_median(surv.get("queue_hours"))}</td>'
            f'<td class="plot">{_range(surv.get("queue_hours"), "First comment")}</td>'
            f'<td class="num">{_median(surv.get("cycle_open_to_merge_hours"))}</td>'
            f'<td class="plot">{_range(surv.get("cycle_open_to_merge_hours"), "Open → merge")}</td>'
            f'<td class="num">{_median(surv.get("time_to_approval_hours"))}</td>'
            f'<td class="num">{_median(surv.get("service_hours"))}</td></tr>')
    return (f'<section><h2>By {_esc(name)}</h2>{note}'
            f'<div class="scroll"><table><thead><tr><th>{_esc(name)}</th><th>n</th>'
            f'<th>State</th><th colspan="2">First comment (median)<br>{_axis()}</th>'
            f'<th colspan="2">Open → merge (median)<br>{_axis()}</th>'
            f'<th>First approval</th><th>Service</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></section>')


def _lenses(data, manifest) -> str:
    by_lens = data.get("by_lens") or {}
    if not by_lens:
        return ""
    note = ('<p class="note">Ordered by group size, not by speed. Groups under ten PRs '
            'are faded: their medians move a lot with one PR.</p>')
    sized, ranges = _size_lenses(manifest), _band_ranges(manifest)
    size_note = _size_note(manifest)
    return "".join(_lens(name, b, (note if i == 0 else "") + (size_note if name in sized else ""),
                         ranges if name in sized else None)
                   for i, (name, b) in enumerate(by_lens.items()))


def _mix(data, manifest) -> str:
    shapes = data.get("shape_distribution") or {}
    sizes = data.get("size_band_distribution") or {}
    out = []
    if shapes:
        out.append(f'<div><h3>Review shape</h3>{_bars(shapes)}</div>')
    if sizes:
        out.append(f'<div><h3>Size band</h3>{_bars(sizes, _SIZE_ORDER, _band_ranges(manifest))}'
                   f'{_size_note(manifest)}</div>')
    corr = (data.get("correlations") or {}).get("size_vs_latency")
    note = ""
    if corr and corr.get("value") is not None:
        note = (f'<p class="note">Size vs latency: {_esc(corr.get("method", "")).title()} '
                f'{corr["value"]:+.2f} (n={corr.get("n", 0)}), an association, not a '
                f'cause.</p>')
    return (f'<section><h2>Mix</h2><div class="cols">{"".join(out)}</div>{note}</section>'
            if out else "")


def _trend(data) -> str:
    months = data.get("longitudinal") or {}
    if not months:
        return ""
    rows = "".join(
        f'<tr><th scope="row">{_esc(m)}</th><td class="num">{_hours(b.get("p90_h"))}</td>'
        f'<td class="num">{_pct(b.get("same_day_rate"))}</td>'
        f'<td class="num">{_pct(b.get("fast_rate"))}</td></tr>'
        for m, b in sorted(months.items(), key=lambda kv: str(kv[0])))
    return (f'<section><h2>By month</h2><p class="note">Iteration latency: author push → '
            f'next reviewer response.</p><table><thead><tr><th>Month</th><th>p90</th>'
            f'<th>Same day</th><th>Within 4h</th></tr></thead><tbody>{rows}</tbody>'
            f'</table></section>')


def _pct(v) -> str:
    """A whole percent that never rounds a few into none or most into all."""
    if v is None:
        return "—"
    if 0 < v < 0.005:
        return "<1%"
    if 0.995 <= v < 1:
        return ">99%"
    return f"{v:.0%}"


def _warnings(data) -> str:
    seen, items = set(), []
    for w in data.get("warnings") or []:
        msg = w.get("message") if isinstance(w, dict) else str(w)
        if msg and msg not in seen:
            seen.add(msg)
            items.append(f"<li>{_esc(msg)}</li>")
    if not items:
        return ""
    return (f'<section><h2>Read with care</h2><ul class="warnings">{"".join(items)}</ul>'
            f'</section>')


_DAY_NAMES = {"mon": "Mon", "tue": "Tue", "wed": "Wed", "thu": "Thu", "fri": "Fri",
              "sat": "Sat", "sun": "Sun"}
_CELLS = (("approved", "Approved"), ("unapproved", "Unapproved"))


def _num(v, fmt="{:g}") -> str:
    return "—" if v is None else fmt.format(v)


def _table(head, rows, cls="num") -> str:
    """A plain table: `head` is header labels, `rows` lists of already-escaped cells
    whose first cell is the row header; `cls` styles the data cells."""
    th = "".join(f"<th>{h}</th>" for h in head)
    body = "".join(f"<tr><th>{r[0]}</th>{''.join(f'<td class={cls}>{c}</td>' for c in r[1:])}"
                   f"</tr>" for r in rows)
    return (f'<div class="scroll"><table><thead><tr>{th}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def _bunching_header(block) -> str:
    window = block.get("window") or {}
    occ = window.get("weekday_occurrences") or {}
    release = block.get("release_day")
    release_text = (f"{_esc(_DAY_NAMES.get(release, release))} "
                    f"({_esc(block.get('release_day_source'))})" if release
                    else "none")
    facts = [
        ("Window", f"{_esc(window.get('from'))} to {_esc(window.get('to'))}"),
        ("timezone", f"{_esc(block.get('timezone'))} ({_esc(block.get('timezone_source'))})"),
        ("Release day", release_text),
        ("Days in window", " ".join(f"{_DAY_NAMES[d]} {_esc(occ.get(d, 0))}"
                                    for d in _DAY_NAMES)),
    ]
    if block.get("pre_window_skipped"):
        facts.append(("Earlier PRs skipped", _esc(block["pre_window_skipped"])))
    dl = "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in facts)
    return f'<dl class="facts bunch">{dl}</dl>'


def _bunching_reviewer(section, release, bots=False) -> str:
    head = ["Day"] + (["R-n"] if release else []) + [
        "Days", "Comments", "Engagements", "Sign-offs", "Merges",
        "Share of comments", "Share of engagements",
        "Author comments", "Author engagements", "Author pushes"]
    rows = []
    for r in section.get("weekdays") or []:
        rev, author = r.get("reviewer") or {}, r.get("author")
        rows.append(
            [_DAY_NAMES.get(r["day"], _esc(r["day"]))]
            + ([_esc(r.get("release_offset") or "—")] if release else [])
            + [_esc(r.get("occurrences")), _esc(rev.get("comments")),
               _esc(rev.get("engagements")), _esc(rev.get("approval_events")),
               _esc(r.get("merges")), _pct(rev.get("share_of_comments")),
               _pct(rev.get("share_of_engagements"))]
            + ([_esc(author.get(k)) for k in ("comments", "engagements", "pushes")]
               if author else ["—"] * 3))
    return (f"<h3>Reviewer activity by weekday</h3><p class=\"note\">Sign-offs count "
            f"approval events{'' if bots else '; the author columns are the control'}.</p>{_table(head, rows)}")


def _bunching_effort(section, approximate) -> str:
    head = ["Day", "PRs touched", "Comments per PR", "Thread depth", "Followed through",
            "Rework after a gap", "Comment length", "Length bands"]
    rows = []
    for r in section.get("weekdays") or []:
        e = r.get("effort") or {}
        followed = e.get("engagements_followed_through")
        length = ("—" if e.get("length_median") is None else
                  f"{e['length_median']:g} ({_num(e.get('length_q1'))}-"
                  f"{_num(e.get('length_q3'))})")
        bands = e.get("length_bands")
        rows.append([
            _DAY_NAMES.get(r["day"], _esc(r["day"])), _num(e.get("prs_touched")),
            _num(e.get("comments_per_pr"), "{:.1f}"), _num(e.get("thread_depth_median")),
            "—" if followed is None else f"{followed:g} ({_pct(e.get('follow_through_share'))})",
            _num(e.get("rework_after_gap")), length,
            "—" if not bands else ", ".join(f"{_esc(b)} {_pct(v)}" for b, v in bands.items())])
    note = (' <span class="badge">approximate: follow-through and rework read from '
            'commit changes</span>' if approximate else "")
    return f"<h3>Effort by weekday{note}</h3>{_table(head, rows)}"


def _bunching_wait(section) -> str:
    head = ["Opened on", "PRs", "Wait p50", "Wait p90", "Seen within 1d",
            "Seen within 3d", "Still waiting"]
    rows = [[_DAY_NAMES.get(r["day"], _esc(r["day"])), _esc(r.get("opened")),
             _hours(r.get("wait_p50_h")), _hours(r.get("wait_p90_h")),
             _pct(r.get("seen_within_1d")), _pct(r.get("seen_within_3d")),
             _num(r.get("still_waiting"))]
            for r in section.get("wait_by_opening_day") or []]
    return f"<h3>Wait by opening weekday</h3>{_table(head, rows)}"


def _bunching_approval(section) -> str:
    am = section.get("approval_merge") or {}
    prs, still = am.get("prs") or {}, am.get("still_open") or {}

    def cell(key):
        nums = ", ".join(f"#{_esc(n)}" for n in prs.get(key) or [])
        open_n = still.get(key) or 0
        return (f"{_esc(am.get(key, 0))}"
                + (f' <span class="sub">{open_n} still open</span>' if open_n else "")
                + (f'<div class="sub">{nums}</div>' if nums else ""))

    rows = [[label, cell(f"{a}_merged"), cell(f"{a}_unmerged")] for a, label in _CELLS]
    lo = am.get("long_open") or {}
    long_open = (f'<p class="note">Open longer than {_esc(lo.get("older_than_days"))} '
                 f'days: {_esc(lo.get("n", 0))}'
                 + (f' ({", ".join(f"#{_esc(n)}" for n in lo.get("prs") or [])})'
                    if lo.get("prs") else "") + "</p>")
    return (f"<h3>Approval x merge</h3><p class=\"note\">Merge rate: "
            f"{_pct(am.get('merge_rate'))}</p>{_table(['', 'Merged', 'Unmerged'], rows, 'cell')}"
            f"{long_open}")


def _bunching_parts(section, block, bots=False) -> str:
    return (_bunching_reviewer(section, block.get("release_day"), bots)
            + _bunching_effort(section, block.get("follow_through_approximate"))
            + _bunching_wait(section) + _bunching_approval(section))


def _bunching(block) -> str:
    """The §17m review-bunching section: header, then the human series, bot PRs last.
    Weekday rows are always Mon..Sun."""
    if not block:
        return ""
    return (f"<section><h2>Review bunching</h2>{_bunching_header(block)}"
            f"{_bunching_parts(block.get('human') or {}, block)}</section>"
            f"<section><h2>Bot-authored PRs</h2><p class=\"note\">The same layout over "
            f"PRs a bot opened; there is no author control.</p>"
            f"{_bunching_parts(block.get('bot_prs') or {}, block, bots=True)}</section>")


_CSS = """
:root{color-scheme:light;--page:#f9f9f7;--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;
--muted:#898781;--grid:#e1e0d9;--rule:rgba(11,11,11,.10);
--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--s4:#eda100}
@media (prefers-color-scheme: dark){:root{color-scheme:dark;--page:#0d0d0d;--surface:#1a1a19;
--ink:#fff;--ink2:#c3c2b7;--muted:#898781;--grid:#2c2c2a;--rule:rgba(255,255,255,.10);
--s1:#3987e5;--s2:#d95926;--s3:#199e70;--s4:#c98500}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);
font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1180px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:22px;margin:0 0 8px}h2{font-size:16px;margin:0 0 8px}
h3{font-size:13px;margin:0 0 6px;color:var(--ink2)}
section{background:var(--surface);border:1px solid var(--rule);border-radius:8px;
padding:16px;margin:16px 0}
.facts{display:flex;flex-wrap:wrap;gap:4px 20px;margin:0;color:var(--ink2)}
.facts div{display:flex;gap:6px}.facts dt{color:var(--muted)}.facts dd{margin:0}
.note{color:var(--ink2);margin:0 0 12px;max-width:72ch}
.tiles{display:flex;flex-wrap:wrap;gap:12px;margin-bottom:12px}
.tile{min-width:110px}.tile .label{color:var(--muted);font-size:12px}
.tile .value{font-size:24px;font-weight:600}
.legend{display:flex;flex-wrap:wrap;gap:12px;color:var(--ink2);font-size:12px;margin-top:4px}
.key{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px}
.scroll{overflow-x:auto}
.statebar svg{display:block;width:100%;max-width:480px;height:auto}
table{border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{padding:5px 10px 5px 0;text-align:left;vertical-align:middle;
border-bottom:1px solid var(--grid)}
thead th{font-weight:600;color:var(--ink2);font-size:12px;vertical-align:bottom}
tbody th{font-weight:500}
td.num{text-align:right;white-space:nowrap}
.sub{color:var(--muted);font-size:11px;font-weight:400}
tr.low{opacity:.5}
.badge{font-size:11px;color:var(--ink2);border:1px solid var(--rule);border-radius:4px;
padding:0 4px;margin-left:4px}
svg text{fill:var(--muted);font-size:10px}
.bars svg text{fill:var(--ink2);font-size:11px}.bars th,.bars td{border:0;padding:1px 8px 1px 0}
.cols{display:flex;flex-wrap:wrap;gap:32px}.cols>div{min-width:0;max-width:100%}
line.grid{stroke:var(--grid);stroke-width:1}
.range{stroke:var(--s1);stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.dot{fill:var(--s1);stroke:var(--surface);stroke-width:2}
.s1{fill:var(--s1);background:var(--s1)}.s2{fill:var(--s2);background:var(--s2)}
.s3{fill:var(--s3);background:var(--s3)}.s4{fill:var(--s4);background:var(--s4)}
.warnings{margin:0;padding-left:18px;color:var(--ink2)}
.facts.bunch{margin-bottom:8px}h2~h3,.scroll+h3,.note+h3{margin-top:16px}
td.cell{vertical-align:top;min-width:12ch;max-width:48ch}
footer{color:var(--muted);font-size:12px;padding:0 4px}
"""


def render_html(aggregate, manifest=None, controls="", trend=None) -> str:
    """The report page for one saved run (§7a). `aggregate` is the dumped
    AggregateMetrics; only its tier-1 blocks are read. `controls` is trusted,
    already-escaped markup placed under the header (the §7c viewer's filter form);
    `trend` is {period, horizon_days, rows} from trend.created_trend (§7d)."""
    data = {k: aggregate.get(k) for k in _TIER1}
    label = (manifest or {}).get("label")
    title = f"Review report — {label}" if label else "Review report"
    body = "".join((_header(data, manifest), controls, _overview(data), _latency(data), _created_trend(trend),
                    _lenses(data, manifest), _mix(data, manifest), _trend(data),
                    _bunching(aggregate.get("bunching")), _warnings(data)))
    return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{_esc(title)}</title><style>{_CSS}</style></head>'
            f'<body><main>{body}<footer>Team-level figures only: no per-person rows. '
            f'Generated by retroscope.</footer></main></body></html>\n')
