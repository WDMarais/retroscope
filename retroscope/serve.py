"""§7c Local viewer — a saved run's cohort, sliced per request (§7b), drawn as §7a.

`Viewer` is the whole behaviour: GET query pairs in, (status, html) out.
`build_app` wraps it in a one-route Starlette app. Per-PR metrics are computed
once, by the caller; a view costs one aggregate and is cached by its filters.
Only tier-1 pages leave the process — no per-PR or per-person view, no JSON
endpoint.
"""

from __future__ import annotations

import calendar
import datetime as _dt
import re
import threading
from collections import Counter, OrderedDict

from starlette.applications import Starlette
from starlette.responses import HTMLResponse
from starlette.routing import Route

from retroscope import aggregate as agg
from retroscope import render
from retroscope.config import load_config
from retroscope.slicing import slice_prs
from retroscope.trend import HORIZONS, PERIODS, created_trend

_OPEN = ("0000-01-01", "9999-12-31")      # an open end of the created window
_CACHE_VIEWS = 64
_TREND_KEYS = ("period", "horizon")        # how the trend is drawn, not what is sliced

_CONTROLS_CSS = """
.controls form{display:flex;flex-wrap:wrap;gap:12px 28px;align-items:flex-end}
.controls fieldset{border:0;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:4px 12px}
.controls legend{color:var(--muted);font-size:12px;padding:0;margin-bottom:4px;width:100%}
.controls label{display:inline-flex;gap:4px;align-items:center;color:var(--ink2)}
.controls select,.controls input,.controls button{font:inherit;color:var(--ink);
background:var(--page);border:1px solid var(--rule);border-radius:6px;padding:4px 8px}
.controls button{cursor:pointer}.controls a{color:var(--ink2)}
"""


class BadQuery(ValueError):
    """A query the viewer refuses (→ 400), naming what was wrong."""


class Viewer:
    def __init__(self, manifest, prs, config, snapshots=(), commit=None):
        self.manifest, self.prs, self.config = manifest, list(prs), config
        self.repos = sorted(manifest.get("cohort") or {p.repo for p in self.prs})
        self.labels = {}
        for p in self.prs:
            for name, label in p.lenses.items():
                self.labels.setdefault(name, Counter())[label] += 1
        # a lens valued by repo restates the repo boxes, so the form leaves it out
        built = load_config(config)
        self.repo_lenses = {name for name, lens in built.lenses.items()
                            if lens.value == "repo"}
        # a size lens lists its bands smallest first; any other, largest label first
        self.band_order = {name: [b.name for b in built.size_bands]
                           for name, lens in built.lenses.items() if lens.value == "size_band"}
        self.months = sorted({p.created_on[:7] for p in self.prs if p.created_on})
        self.snapshot = ({"earliest": min(snapshots), "latest": max(snapshots)}
                         if snapshots else manifest.get("snapshot"))
        self.commit = commit
        self._views, self._lock = OrderedDict(), threading.Lock()

    # ── query → filters ─────────────────────────────────────────────────────
    def parse(self, query):
        """GET (key, value) pairs → slice filters; BadQuery on anything unknown."""
        repos, lenses, dates = set(), {}, {}
        for key, value in query:
            value = value.strip()
            if not value:
                continue                                 # an empty form field
            if key == "repo":
                if value not in self.repos:
                    raise BadQuery(f"unknown repo '{value}' (this run: "
                                   f"{', '.join(self.repos)})")
                repos.add(value)
            elif key.startswith("lens."):
                name = key[len("lens."):]
                if name not in self.labels:
                    raise BadQuery(f"unknown lens '{name}' (this run: "
                                   f"{', '.join(sorted(self.labels)) or 'none'})")
                if value not in self.labels[name]:
                    raise BadQuery(f"lens '{name}' has no label '{value}'")
                lenses[name] = value
            elif key in ("from", "to", "month"):
                dates[key] = value
            elif key in _TREND_KEYS:
                continue                                 # see options()
            else:
                raise BadQuery(f"unknown parameter '{key}'")
        return {"repos": sorted(repos) or None, "created": _window(dates),
                "lenses": dict(sorted(lenses.items()))}

    def options(self, query):
        """GET pairs → the trend's {period, horizon}; BadQuery on a value not offered."""
        chosen = {"period": PERIODS[0], "horizon": 30}
        for key, value in query:
            value = value.strip()
            if key == "period" and value:
                if value not in PERIODS:
                    raise BadQuery(f"period: '{value}' is not one of {', '.join(PERIODS)}")
                chosen["period"] = value
            elif key == "horizon" and value:
                if value not in {str(h) for h in HORIZONS}:
                    raise BadQuery(f"horizon: '{value}' is not one of "
                                   f"{', '.join(map(str, HORIZONS))} (days)")
                chosen["horizon"] = int(value)
        return chosen

    # ── filters → page ──────────────────────────────────────────────────────
    def respond(self, query):
        """(status, html) for one GET query."""
        try:
            filters, options = self.parse(query), self.options(query)
        except BadQuery as exc:
            return 400, _error_page(str(exc))
        return 200, self.page(filters, **options)

    def page(self, filters, period=PERIODS[0], horizon=30):
        key = (tuple(filters["repos"] or ()), filters["created"],
               tuple(filters["lenses"].items()), period, horizon)
        with self._lock:
            if key in self._views:
                self._views.move_to_end(key)
                return self._views[key]
        members = slice_prs(self.prs, **filters)
        data = agg.aggregate(members, self.config).model_dump(mode="json")
        as_of = (self.snapshot or {}).get("earliest")
        trend = {"period": period, "horizon_days": horizon,
                 "rows": created_trend(members, period, horizon, as_of and as_of[:10],
                                       self._created_window(filters))}
        html = render.render_html(data, self._manifest(filters),
                                  self._controls(filters, period, horizon), trend)
        with self._lock:
            self._views[key] = html
            while len(self._views) > _CACHE_VIEWS:
                self._views.popitem(last=False)
        return html

    def _created_window(self, filters):
        """The created window PRs were chosen by: the run's, narrowed by the slice's."""
        run = (self.manifest.get("options") or {}).get("created") or _OPEN
        run = [d or o for d, o in zip(run, _OPEN)]
        frm, to = filters["created"] or _OPEN
        return max(run[0], frm), min(run[1], to)

    def _manifest(self, filters):
        """The header's provenance for this view: the slice, what was loaded."""
        options = dict(self.manifest.get("options") or {})
        if filters["created"]:
            options["created"] = ["…" if d in _OPEN else d for d in filters["created"]]
        repos = filters["repos"] or self.repos
        return {**self.manifest, "command": "serve", "retroscope_commit": self.commit,
                "slice": _describe(filters), "snapshot": self.snapshot,
                "cohort": {r: None for r in repos}, "options": options}

    def _controls(self, filters, period=PERIODS[0], horizon=30):
        esc = render._esc
        chosen = set(filters["repos"] or ())
        repo_boxes = "".join(
            f'<label><input type="checkbox" name="repo" value="{esc(r)}"'
            f'{" checked" if r in chosen else ""}>{esc(r)}</label>' for r in self.repos)
        frm, to = filters["created"] or _OPEN
        month = next((m for m in self.months if (frm, to) == _month_window(m)), "")
        month_opts = "".join(
            f'<option value="{esc(m)}"{" selected" if m == month else ""}>{esc(m)}</option>'
            for m in self.months)
        # a whole month shows in the month picker; any other window in the dates
        frm_v = "" if month or frm == _OPEN[0] else frm
        to_v = "" if month or to == _OPEN[1] else to
        lens_selects = "".join(self._lens_select(name, filters)
                               for name in sorted(self.labels) if name not in self.repo_lenses)
        return (f'<style>{_CONTROLS_CSS}</style><section class="controls">'
                f'<form method="get" action="">'
                f'<fieldset><legend>Repos (none ticked = all)</legend>{repo_boxes}</fieldset>'
                f'<fieldset><legend>Created</legend>'
                f'<label>month <select name="month"><option value="">any</option>'
                f'{month_opts}</select></label>'
                f'<label>or from <input type="date" name="from" value="{esc(frm_v)}"></label>'
                f'<label>to <input type="date" name="to" value="{esc(to_v)}"></label>'
                f'</fieldset>'
                f'<fieldset><legend>Lenses</legend>{lens_selects}</fieldset>'
                f'<fieldset><legend>Trend</legend>'
                f'<label>by {_select("period", PERIODS, period)}</label>'
                f'<label>within {_select("horizon", HORIZONS, horizon)} days</label>'
                f'</fieldset>'
                f'<fieldset><button type="submit">Show</button>'
                f'<a href="?">Reset</a></fieldset></form></section>')

    def _lens_select(self, name, filters):
        """Labels in band order (a size lens) or by their size in the run; each count
        is within the current slice, ignoring this lens's own pick."""
        esc, current = render._esc, filters["lenses"].get(name)
        others = {k: v for k, v in filters["lenses"].items() if k != name}
        within = Counter(p.lenses[name] for p in slice_prs(
            self.prs, repos=filters["repos"], created=filters["created"], lenses=others))
        opts = "".join(
            f'<option value="{esc(label)}"{" selected" if label == current else ""}>'
            f'{esc(label)} ({within[label]})</option>'
            for label in self._label_order(name))
        return (f'<label>{esc(name)} <select name="lens.{esc(name)}">'
                f'<option value="">all</option>{opts}</select></label>')

    def _label_order(self, name):
        counts = self.labels[name]
        if name in self.band_order:
            bands = self.band_order[name]
            return sorted(counts, key=lambda l: bands.index(l) if l in bands else len(bands))
        return [label for label, _ in sorted(counts.items(), key=lambda kv: -kv[1])]

def _select(name, values, current):
    esc = render._esc
    opts = "".join(f'<option value="{esc(v)}"{" selected" if v == current else ""}>'
                   f'{esc(v)}</option>' for v in values)
    return f'<select name="{esc(name)}">{opts}</select>'


def _window(dates):
    """month, or from / to (either open) → an inclusive (FROM, TO), or None."""
    if "month" in dates:
        if {"from", "to"} & dates.keys():
            raise BadQuery("give month or from / to, not both")
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", dates["month"]):
            raise BadQuery(f"month: '{dates['month']}' is not a month (YYYY-MM)")
        return _month_window(dates["month"])
    if not dates:
        return None
    for key, day in dates.items():
        try:
            _dt.date.fromisoformat(day)
        except ValueError:
            raise BadQuery(f"{key}: '{day}' is not a date (YYYY-MM-DD)") from None
    frm, to = dates.get("from", _OPEN[0]), dates.get("to", _OPEN[1])
    if frm > to:
        raise BadQuery(f"from {frm} is after to {to}")
    return frm, to


def _month_window(month):
    year, mon = int(month[:4]), int(month[5:7])
    return f"{month}-01", f"{month}-{calendar.monthrange(year, mon)[1]:02d}"


def _describe(filters):
    parts = list(filters["repos"] or ["all repos"])
    if filters["created"]:
        frm, to = filters["created"]
        parts.append(f"created {'…' if frm == _OPEN[0] else frm} → "
                     f"{'…' if to == _OPEN[1] else to}")
    parts += [f"{name} = {label}" for name, label in filters["lenses"].items()]
    return " · ".join(parts)


def _error_page(message):
    esc = render._esc
    return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>Bad request</title><style>{render._CSS}</style></head>'
            f'<body><main><section><h2>That view can\'t be shown</h2>'
            f'<p class="note">{esc(message)}</p><p><a href="?">Back to the whole cohort</a>'
            f'</p></section></main></body></html>\n')


def build_app(viewer):
    """The one-route Starlette app over a Viewer."""
    def index(request):                  # sync: Starlette runs it in its threadpool
        status, page = viewer.respond(request.query_params.multi_items())
        return HTMLResponse(page, status_code=status)

    return Starlette(routes=[Route("/", index)])
