"""Small, dependency-free statistics helpers (numpy only).

Used by analysis/stats.py. Implemented here rather than imported from SciPy so
that the analysis keeps the same three dependencies as before (numpy, pandas,
matplotlib). Each function is checked against textbook values in
analysis/test_stats_util.py.
"""

import itertools
import math

import numpy as np


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (Lentz's method)."""
    tiny, eps = 1e-300, 3e-16
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 500):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta function I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(lbeta + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_sf2(t: float, df: float) -> float:
    """Two-sided p-value P(|T| >= |t|) for Student's t with df degrees of freedom."""
    if not np.isfinite(t):
        return 0.0
    return betainc(df / 2.0, 0.5, df / (df + t * t))


def t_ppf975(df: float) -> float:
    """0.975 quantile of Student's t (for 95% confidence intervals), by bisection."""
    lo, hi = 0.0, 1000.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if t_sf2(mid, df) > 0.05:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def mean_ci95(x) -> tuple[float, float, float]:
    """Mean and t-based 95% confidence interval."""
    x = np.asarray(x, dtype=float)
    x = x[~np.isnan(x)]
    n = len(x)
    m = float(x.mean()) if n else float("nan")
    if n < 2:
        return m, float("nan"), float("nan")
    half = t_ppf975(n - 1) * x.std(ddof=1) / math.sqrt(n)
    return m, m - half, m + half


def welch(x, y) -> dict:
    """Welch's t-test for a difference in means (y - x), with a 95% CI."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    nx, ny = len(x), len(y)
    vx, vy = x.var(ddof=1), y.var(ddof=1)
    diff = y.mean() - x.mean()
    se2 = vx / nx + vy / ny
    if se2 == 0:
        p = 1.0 if diff == 0 else 0.0
        return {"diff": diff, "ci_lo": diff, "ci_hi": diff, "t": float("nan"),
                "df": float("nan"), "p": p}
    df = se2 ** 2 / ((vx / nx) ** 2 / (nx - 1) + (vy / ny) ** 2 / (ny - 1))
    t = diff / math.sqrt(se2)
    half = t_ppf975(df) * math.sqrt(se2)
    return {"diff": diff, "ci_lo": diff - half, "ci_hi": diff + half, "t": t, "df": df,
            "p": t_sf2(t, df)}


def permutation_p(x, y) -> float:
    """Exact two-sided permutation test on the difference in means.

    All ways of splitting the pooled runs into groups of the original sizes are
    enumerated (252 for 5 vs 5), so no distributional assumption is needed.
    """
    x, y = np.asarray(x, float), np.asarray(y, float)
    pooled = np.concatenate([x, y])
    nx = len(x)
    observed = abs(y.mean() - x.mean())
    total = count = 0
    for idx in itertools.combinations(range(len(pooled)), nx):
        mask = np.zeros(len(pooled), dtype=bool)
        mask[list(idx)] = True
        d = abs(pooled[~mask].mean() - pooled[mask].mean())
        count += d >= observed - 1e-12
        total += 1
    return count / total


def hedges_g(x, y) -> float:
    """Standardised difference in means (y - x) with small-sample correction."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    nx, ny = len(x), len(y)
    sp = math.sqrt(((nx - 1) * x.var(ddof=1) + (ny - 1) * y.var(ddof=1)) / (nx + ny - 2))
    if sp == 0:
        return float("nan")
    j = 1.0 - 3.0 / (4.0 * (nx + ny) - 9.0)
    return j * (y.mean() - x.mean()) / sp


def holm(pvalues) -> np.ndarray:
    """Holm-Bonferroni adjusted p-values (controls the family-wise error rate)."""
    p = np.asarray(pvalues, dtype=float)
    order = np.argsort(p)
    m = len(p)
    adjusted = np.empty(m)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, (m - rank) * p[i])
        adjusted[i] = min(1.0, running)
    return adjusted


def bh(pvalues) -> np.ndarray:
    """Benjamini-Hochberg adjusted p-values (q-values; control the false discovery rate)."""
    p = np.asarray(pvalues, dtype=float)
    m = len(p)
    order = np.argsort(p)[::-1]
    adjusted = np.empty(m)
    running = 1.0
    for k, i in enumerate(order):
        rank = m - k
        running = min(running, p[i] * m / rank)
        adjusted[i] = running
    return adjusted


def t_ppf_upper(alpha_one_sided: float, df: float) -> float:
    """Quantile t such that P(T > t) = alpha_one_sided, by bisection."""
    lo, hi = 0.0, 1000.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if t_sf2(mid, df) / 2.0 > alpha_one_sided:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def min_detectable_d(n1: int, n2: int, alpha: float = 0.05, power: float = 0.8) -> float:
    """Smallest standardised difference a two-sided two-sample t-test detects.

    Standard approximation d = (t_{1-alpha/2} + t_{power}) * sqrt(1/n1 + 1/n2)
    with n1 + n2 - 2 degrees of freedom (e.g. about 2.0 for 5 vs 5 runs)."""
    df = n1 + n2 - 2
    return (t_ppf_upper(alpha / 2.0, df) + t_ppf_upper(1.0 - power, df)) * math.sqrt(1 / n1 + 1 / n2)


def tost(x, y, low: float, high: float, alpha: float = 0.05) -> dict:
    """Revision 4: Welch two one-sided tests (TOST) for equivalence of means.

    Tests whether the difference y - x lies inside the equivalence margin
    (low, high), low < 0 < high: H0 is diff <= low or diff >= high. p_tost is
    the larger of the two one-sided p-values; equivalence is shown at level
    alpha exactly when the (1 - 2 alpha) confidence interval (90% for alpha
    0.05) lies inside the margin. p_upper alone is the one-sided
    non-inferiority test that y is not worse than x by `high` or more
    (for metrics where larger is worse)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    nx, ny = len(x), len(y)
    diff = y.mean() - x.mean()
    se2 = x.var(ddof=1) / nx + y.var(ddof=1) / ny
    if se2 == 0:
        inside = low < diff < high
        p = 0.0 if inside else 1.0
        return {"diff": diff, "ci90_lo": diff, "ci90_hi": diff, "df": float("nan"),
                "p_lower": p, "p_upper": p, "p_tost": p, "equivalent": inside}
    se = math.sqrt(se2)
    df = se2 ** 2 / ((x.var(ddof=1) / nx) ** 2 / (nx - 1) + (y.var(ddof=1) / ny) ** 2 / (ny - 1))

    def upper_tail(t: float) -> float:  # P(T >= t)
        return t_sf2(t, df) / 2.0 if t >= 0 else 1.0 - t_sf2(t, df) / 2.0

    p_lower = upper_tail((diff - low) / se)        # H0: diff <= low
    p_upper = 1.0 - upper_tail((diff - high) / se)  # H0: diff >= high
    half = t_ppf_upper(alpha, df) * se
    p = max(p_lower, p_upper)
    return {"diff": diff, "ci90_lo": diff - half, "ci90_hi": diff + half, "df": df,
            "p_lower": p_lower, "p_upper": p_upper, "p_tost": p, "equivalent": p < alpha}
