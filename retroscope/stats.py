"""Domain-free statistics — the single stat surface (LEAF, the DuckDB seam).

ARCHITECTURE decision 1: no inline stat math anywhere else in the codebase; a
later DuckDB port swaps this module's internals + the aggregation group-by only.
Empty input → None stats (never a defaulted 0.0 — the genuine-zero guard).
"""

from __future__ import annotations

import numpy as np

from retroscope.records import Distribution, SurvivalEstimate


def _clean(values):
    return [float(v) for v in values if v is not None]


def median(values):
    vals = _clean(values)
    if not vals:
        return None
    return float(np.median(vals))


def percentile(values, q):
    vals = _clean(values)
    if not vals:
        return None
    return float(np.percentile(vals, q))  # linear interpolation (numpy default)


def mean(values):
    vals = _clean(values)
    if not vals:
        return None
    return float(np.mean(vals))


def distribution(values) -> Distribution:
    vals = _clean(values)
    n = len(vals)
    if n == 0:
        return Distribution(median=None, p90=None, mean=None, n=0,
                            tail_dominance_flag=False)
    med = float(np.median(vals))
    mn = float(np.mean(vals))
    tail = mn > 2 * med
    return Distribution(median=med, p90=float(np.percentile(vals, 90)),
                        mean=mn, n=n, tail_dominance_flag=bool(tail))


def survival(durations, censored) -> SurvivalEstimate:
    """Kaplan–Meier median/p90 of `durations`, where censored[i] marks a lower
    bound (clock still running). A quantile is the first time the survival curve
    drops to ≤ 1−q; if it never does, that quantile is None and not reached."""
    pairs = [(float(d), bool(c)) for d, c in zip(durations, censored) if d is not None]
    n = len(pairs)
    n_censored = sum(1 for _, c in pairs if c)
    if n == 0:
        return SurvivalEstimate(n=0, n_censored=0)

    from lifelines import KaplanMeierFitter
    kmf = KaplanMeierFitter().fit([d for d, _ in pairs],
                                  event_observed=[not c for _, c in pairs])
    curve = kmf.survival_function_.iloc[:, 0]

    def quantile(q):                       # q = survival level: 0.5 → median, 0.1 → p90
        # tolerance: the KM product (e.g. 5/6·4/5·3/4) can land a hair above an
        # exact 0.5, which would otherwise skip the step that genuinely reaches it
        hit = curve[curve <= q + 1e-9]
        return (float(hit.index[0]), True) if len(hit) else (None, False)

    med, med_ok = quantile(0.5)
    p90, p90_ok = quantile(0.1)
    return SurvivalEstimate(median=med, p90=p90, median_reached=med_ok,
                            p90_reached=p90_ok, n=n, n_censored=n_censored)


def spearman(xs, ys):
    """Spearman rank correlation with method + n metadata (§7)."""
    from scipy.stats import spearmanr
    x = _clean(xs)
    y = _clean(ys)
    n = min(len(x), len(y))
    x, y = x[:n], y[:n]
    # n<2 or a constant axis → rank correlation is undefined (scipy would warn and
    # return nan). Report it honestly as None, never a fabricated 0.0.
    if n < 2 or len(set(x)) < 2 or len(set(y)) < 2:
        return {"value": None, "method": "SPEARMAN", "n": n}
    rho, _ = spearmanr(x, y)
    return {"value": None if np.isnan(rho) else float(rho), "method": "SPEARMAN", "n": n}
