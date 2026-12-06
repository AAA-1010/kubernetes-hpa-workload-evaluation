"""Checks the statistics helpers against textbook values.

Usage:  python analysis/test_stats_util.py      (prints "all checks passed")
"""

import math

import numpy as np

from stats_util import bh, min_detectable_d, t_ppf_upper, hedges_g, holm, mean_ci95, permutation_p, t_ppf975, t_sf2, tost, welch


def close(a, b, tol=1e-3):
    assert abs(a - b) <= tol, (a, b)


def main() -> None:
    # Student t critical values (two-sided 5%) from standard tables.
    for df, crit in [(1, 12.706), (2, 4.303), (4, 2.776), (8, 2.306), (30, 2.042)]:
        close(t_ppf975(df), crit, 2e-3)
        close(t_sf2(crit, df), 0.05, 5e-4)
    close(t_sf2(0.0, 5), 1.0)
    # Two-sided p for t = 3.0, df = 10 is 0.01334.
    close(t_sf2(3.0, 10), 0.01334, 1e-4)

    # Mean and CI of 1..5: mean 3, sd 1.5811, half-width 2.776 * 1.5811 / sqrt(5).
    m, lo, hi = mean_ci95([1, 2, 3, 4, 5])
    close(m, 3.0)
    close(hi - m, 2.776 * 1.5811 / math.sqrt(5), 2e-3)

    # Welch test on two clearly separated groups: difference 2.92, significant.
    x = [19.1, 20.3, 21.0, 18.7, 20.5]
    y = [22.0, 23.4, 21.9, 24.1, 22.8]
    w = welch(x, y)
    close(w["diff"], 2.92, 1e-6)
    assert w["p"] < 0.01 and w["ci_lo"] > 0

    # Permutation test: completely separated 5 vs 5 gives the minimum p = 2/252.
    close(permutation_p([1, 2, 3, 4, 5], [6, 7, 8, 9, 10]), 2 / 252, 1e-9)
    close(permutation_p([1, 2, 3], [1, 2, 3]), 1.0, 1e-9)

    # Holm: p = (0.01, 0.04, 0.03) -> (0.03, 0.06, 0.06).
    np.testing.assert_allclose(holm([0.01, 0.04, 0.03]), [0.03, 0.06, 0.06])
    # Benjamini-Hochberg: sorted 0.01, 0.03, 0.04 -> 0.03, 0.04, 0.04
    np.testing.assert_allclose(bh([0.01, 0.04, 0.03]), [0.03, 0.04, 0.04])
    np.testing.assert_allclose(bh([0.5]), [0.5])
    # t quantiles: t_{0.975, 8} = 2.306, t_{0.80, 8} = 0.889 (tables)
    close(t_ppf_upper(0.025, 8), 2.306)
    close(t_ppf_upper(0.20, 8), 0.889)
    # 5 vs 5 runs, alpha 0.05, power 0.8: d of about 2.0
    close(min_detectable_d(5, 5), (2.306 + 0.889) * (0.4 ** 0.5), 2e-3)

    # Hedges' g of two groups one pooled SD apart (n = 5 each) is 1 * (1 - 3/31).
    g = hedges_g([0, 1, 2, 3, 4], [1.5811, 2.5811, 3.5811, 4.5811, 5.5811])
    close(g, 1 - 3 / 31, 1e-3)
    # TOST (revision 4). Equal variances and sizes: Welch df = 8. Groups with
    # means 10.0 and 10.2 and SD 0.5 (n = 5): se = sqrt(2 * 0.25 / 5) = 0.3162.
    a = [9.5, 9.75, 10.0, 10.25, 10.5]
    b = [v + 0.2 for v in a]
    t = tost(a, b, -1.0, 1.0)
    se = (2 * a_var(a) / 5) ** 0.5
    close(t["diff"], 0.2, 1e-9)
    close(t["df"], 8.0, 1e-9)
    # p_lower = P(T_8 >= (0.2 + 1) / se), p_upper = P(T_8 >= (1 - 0.2) / se)
    close(t["p_lower"], t_sf2((1.2) / se, 8) / 2, 1e-9)
    close(t["p_upper"], t_sf2((0.8) / se, 8) / 2, 1e-9)
    close(t["p_tost"], max(t["p_lower"], t["p_upper"]), 1e-12)
    # Duality: equivalent at 5% exactly when the 90% CI lies inside the margin.
    close(t["ci90_hi"] - t["diff"], 1.860 * se, 2e-3)  # t_{0.95, 8} = 1.860
    for m in (0.5, 0.7, 0.8, 0.9, 1.0, 2.0):
        r = tost(a, b, -m, m)
        assert r["equivalent"] == (r["ci90_lo"] > -m and r["ci90_hi"] < m), m
    assert tost(a, b, -2.0, 2.0)["equivalent"] and not tost(a, b, -0.3, 0.3)["equivalent"]
    print("all checks passed")


def a_var(v):
    return float(np.var(v, ddof=1))


if __name__ == "__main__":
    main()
