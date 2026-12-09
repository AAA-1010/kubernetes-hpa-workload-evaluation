"""2x2x2 factorial analysis of the HPA parameters (revision 2).

Factors (bursty workload, configurations fx-t<T>-<U>-d<D>):
  T  CPU target            80% (-1)  vs 50% (+1)
  U  scale-up rule         default (-1)  vs 2 pods per 15 s (+1)
  D  scale-down window     300 s (-1)  vs 60 s (+1)

For each metric the replicated full factorial is fitted by least squares
with -1/+1 coding and all interactions:
  y = b0 + bT T + bU U + bD D + bTU TU + bTD TD + bUD UD + bTUD TUD + e
The effect of a term is 2b (the change from the -1 to the +1 level, averaged
over the other factors); each is tested with a t-test on the residual
degrees of freedom (n - 8), Holm-adjusted over the seven terms of a metric.

Inputs:  <out>/run_metrics.csv      (results/processed or results/testbed_b/processed)
Outputs: <out>/factorial.csv, paper/tables/factorial[_b].tex

Usage:  python analysis/factorial.py   (HPA_OUT=results/testbed_b/processed for testbed B)
"""

import itertools
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from batches import study_runs  # noqa: E402
from stats_util import holm, permutation_p, t_sf2, welch  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / os.environ.get("HPA_OUT", "results/processed")
SUFFIX = "" if "HPA_OUT" not in os.environ else "_b"
TABLES = REPO / "paper" / "tables"
METRICS = [("sla_violation_pct", "SLA viol.\\ (pp)", 1), ("pod_seconds", "Pod-s", 0),
           ("failures", "Failed req.", 1), ("lat_p95_ms", "p95 (ms)", 0)]
TERMS = ["T", "U", "D", "TU", "TD", "UD", "TUD"]
# Corners whose manifest is identical, after filling in the documented HPA
# defaults, to a configuration run in an earlier session (main experiment or
# one-factor study): a replication check across sessions.
SAME_AS = {"fx-t80-udef-d300": "default", "fx-t50-udef-d300": "ofat-target50",
           "fx-t80-udef-d60": "ofat-down60", "fx-t80-u2p-d300": "ofat-up2"}
LABEL = {"T": "Target 50\\%", "U": "Up 2 pods/15\\,s", "D": "Down window 60\\,s",
         "TU": "Target $\\times$ Up", "TD": "Target $\\times$ Down", "UD": "Up $\\times$ Down",
         "TUD": "Three-way"}


def coded(config: str) -> dict:
    _, t, u, d = config.split("-")
    return {"T": 1 if t == "t50" else -1, "U": 1 if u == "u2p" else -1,
            "D": 1 if d == "d60" else -1}


def fit(df: pd.DataFrame, metric: str) -> list[dict]:
    d = df.dropna(subset=[metric])
    X = [np.ones(len(d))]
    for term in TERMS:
        X.append(np.prod([d[f] for f in term], axis=0).astype(float))
    X = np.column_stack(X)
    y = d[metric].to_numpy(float)
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    df_res = len(y) - X.shape[1]
    s2 = resid @ resid / df_res
    cov = s2 * np.linalg.inv(X.T @ X)
    rows = []
    for i, term in enumerate(TERMS, start=1):
        se = np.sqrt(cov[i, i])
        t = beta[i] / se if se > 0 else float("nan")
        rows.append({"metric": metric, "term": term, "effect": 2 * beta[i], "se_effect": 2 * se,
                     "t": t, "df": df_res, "p": t_sf2(t, df_res) if np.isfinite(t) else float("nan")})
    ps = [r["p"] for r in rows]
    for r, ph in zip(rows, holm(ps)):
        r["p_holm"] = ph
    return rows


def main() -> None:
    runs = study_runs(pd.read_csv(OUT / "run_metrics.csv"))
    # Closed loop (Locust) only: the open-loop corners (r5_open_factorial,
    # "-open-even") are analysed by open_closed.py.
    fx = runs[runs["config"].str.startswith("fx-") & (runs["workload"] == "bursty")
              & (runs["generator"] == "locust")].copy()
    if fx.empty:
        sys.exit("no factorial runs (fx-*) in run_metrics.csv")
    for k, v in fx["config"].map(coded).apply(pd.Series).items():
        fx[k] = v
    counts = fx.groupby("config").size()
    rows = [r for m, _, _ in METRICS for r in fit(fx, m)]
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "factorial.csv", index=False)
    cells = fx.groupby("config")[[m for m, _, _ in METRICS]].mean()
    cells.to_csv(OUT / "factorial_cells.csv")

    # Replication: each corner against its earlier twin (Welch and permutation,
    # Holm over all pairs and metrics). Main-experiment runs: Locust only.
    rep_rows = []
    base = runs[(runs["workload"] == "bursty") & (runs["generator"] == "locust")]
    for corner, twin in SAME_AS.items():
        x = base[base["config"] == twin]
        y = fx[fx["config"] == corner]
        if x.empty or y.empty:
            continue
        for m, _, _ in METRICS:
            xa, ya = x[m].dropna(), y[m].dropna()
            w = welch(xa, ya)
            rep_rows.append({"corner": corner, "earlier": twin, "metric": m, "n_earlier": len(xa),
                             "n_corner": len(ya), "mean_earlier": xa.mean(), "mean_corner": ya.mean(),
                             "diff": w["diff"], "ci_lo": w["ci_lo"], "ci_hi": w["ci_hi"],
                             "p_welch": w["p"], "p_perm": permutation_p(xa, ya)})
    if rep_rows:
        rep = pd.DataFrame(rep_rows)
        rep["p_welch_holm"] = holm(rep["p_welch"].to_numpy())
        rep["p_perm_holm"] = holm(rep["p_perm"].to_numpy())
        rep.to_csv(OUT / "factorial_replication.csv", index=False)
        print(f"replication: {len(rep)} comparisons, "
              f"{int((rep['p_welch_holm'] < 0.05).sum())} significant (Welch, Holm)")
        print(rep[["corner", "earlier", "metric", "mean_earlier", "mean_corner", "p_welch",
                   "p_welch_holm"]].round(3).to_string(index=False))

    def p_fmt(p):
        return "$<$0.001" if p < 0.001 else f"{p:.3f}"

    lines = ["\\begin{tabular}{l" + "rr" * len(METRICS) + "}", "\\toprule",
             "Term & " + " & ".join(f"\\multicolumn{{2}}{{c}}{{{lab}}}" for _, lab, _ in METRICS)
             + " \\\\",
             " & " + " & ".join(["Effect & $p_{\\mathrm{Holm}}$"] * len(METRICS)) + " \\\\",
             "\\midrule"]
    for term in TERMS:
        cells_t = []
        for m, _, dg in METRICS:
            r = res[(res["metric"] == m) & (res["term"] == term)].iloc[0]
            eff = f"{r['effect']:+.{dg}f}".replace("-", "$-$")
            p = p_fmt(r["p_holm"])
            if r["p_holm"] < 0.05:  # significant effects in bold
                eff, p = f"\\textbf{{{eff}}}", f"\\textbf{{{p}}}"
            cells_t += [eff, p]
        lines.append(f"{LABEL[term]} & " + " & ".join(cells_t) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    TABLES.mkdir(parents=True, exist_ok=True)
    (TABLES / f"factorial{SUFFIX}.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"factorial: {len(fx)} runs, {counts.min()}-{counts.max()} per corner -> "
          f"{(OUT / 'factorial.csv').relative_to(REPO)}")
    print(res[res["p_holm"] < 0.05][["metric", "term", "effect", "p_holm"]].to_string(index=False))


if __name__ == "__main__":
    main()
