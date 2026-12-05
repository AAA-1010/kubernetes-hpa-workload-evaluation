"""Sensitivity of the main comparisons to the load generator and the sessions.

Revision 3 (reviewer: "provide a sensitivity analysis addressing the influence
of the Locust CPU warning and synchronisation effects on the principal
results" and "establish whether pooling the two sessions affects the
conclusions"). Every comparison of the main experiment (four configurations,
three workloads, six metrics, six pairs) is recomputed under each variant, with
the same families and Holm's correction as stats.py:

  testbed A
    original     : as reported (Welch, Holm within workload x metric)
    no_warned    : without the run(s) in which Locust reported CPU overload
    session_adj  : least squares  y ~ configuration + session
    sync_adj     : least squares  y ~ configuration + arrival synchronisation
    both_sessions: the difference has the same sign within each session
  testbed B
    original     : as reported
    sync_adj     : least squares  y ~ configuration + arrival synchronisation
    open_loop    : the same comparison with the open-loop generator

A comparison is *retained* when it is significant (Holm-adjusted p < 0.05)
with the same sign as in the original analysis.

Writes results/processed/robustness.csv and paper/tables/robustness.tex.
Run after stats.py and testbed_b.py.
"""

import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stats_util import holm, t_sf2, welch  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
A_DIR = REPO / "results" / "processed"
B_DIR = REPO / "results" / "testbed_b" / "processed"
TABLES = REPO / "paper" / "tables"

MAIN = ["fixed", "default", "responsive", "balanced"]
WORKLOADS = ["steady", "bursty", "periodic"]
METRICS = ["sla_violation_pct", "lat_p95_ms", "lat_p95_all_ms", "failure_pct", "pod_seconds",
           "goodput_rps"]
METRIC_LABEL = {"sla_violation_pct": "SLA violations", "lat_p95_ms": "p95 latency",
                "lat_p95_all_ms": "p95$^{*}$", "failure_pct": "Failed requests",
                "pod_seconds": "Pod-seconds", "goodput_rps": "Goodput"}


def warned_runs(raw: Path) -> set[str]:
    """Runs whose Locust output contains its CPU overload warning (above 90%)."""
    out = set()
    for d in raw.iterdir():
        f = d / "locust_stdout.txt"
        if f.exists() and "CPU usage above" in f.read_text(encoding="utf-8", errors="replace"):
            out.add(d.name)
    return out


def ols_p(y: np.ndarray, x: np.ndarray, cov: np.ndarray) -> tuple[float, float]:
    """Coefficient of the 0/1 configuration indicator x in y ~ 1 + x + cov,
    with its two-sided t-test p-value (classical standard errors)."""
    X = np.column_stack([np.ones_like(y), x] + ([cov] if cov.ndim == 1 else list(cov.T)))
    n, k = X.shape
    if np.linalg.matrix_rank(X) < k or n <= k:
        return np.nan, np.nan
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    s2 = resid @ resid / (n - k)
    se = np.sqrt(s2 * np.linalg.inv(X.T @ X)[1, 1])
    if se == 0:
        return beta[1], (1.0 if beta[1] == 0 else 0.0)
    return beta[1], t_sf2(beta[1] / se, n - k)


def comparisons(runs: pd.DataFrame, how: str) -> pd.DataFrame:
    rows = []
    for w in WORKLOADS:
        for m in METRICS:
            fam = []
            for a, b in itertools.combinations(MAIN, 2):
                g = runs[(runs["workload"] == w) & runs["config"].isin([a, b])].dropna(subset=[m])
                x, y = g[g["config"] == a][m], g[g["config"] == b][m]
                r = {"workload": w, "metric": m, "a": a, "b": b, "n": len(g)}
                if len(x) < 2 or len(y) < 2:
                    r.update(diff=np.nan, p=np.nan)
                elif how == "welch":
                    t = welch(x, y)
                    r.update(diff=t["diff"], p=t["p"])
                else:
                    ind = (g["config"] == b).to_numpy(float)
                    if how == "session":
                        cov = (g["batch"] == "revision1").to_numpy(float)
                    else:  # sync
                        cov = g["arrival_sync_pct"].to_numpy(float)
                    d, p = ols_p(g[m].to_numpy(float), ind, cov)
                    r.update(diff=d, p=p)
                fam.append(r)
            ps = [r["p"] for r in fam]
            ok = [i for i, p in enumerate(ps) if not np.isnan(p)]
            adj = holm([ps[i] for i in ok]) if ok else []
            for r in fam:
                r["p_holm"] = np.nan
            for i, v in zip(ok, adj):
                fam[i]["p_holm"] = v
            rows += fam
    return pd.DataFrame(rows)


def session_signs(runs: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for w in WORKLOADS:
        for m in METRICS:
            for a, b in itertools.combinations(MAIN, 2):
                r = {"workload": w, "metric": m, "a": a, "b": b}
                for s in ("main", "revision1"):
                    g = runs[(runs["workload"] == w) & (runs["batch"] == s)]
                    r[f"diff_{s}"] = (g[g["config"] == b][m].mean() - g[g["config"] == a][m].mean())
                rows.append(r)
    return pd.DataFrame(rows)


KEY = ["workload", "metric", "a", "b"]


def retained(orig: pd.DataFrame, var: pd.DataFrame, name: str) -> pd.DataFrame:
    v = var[KEY + ["diff", "p_holm"]].rename(columns={"diff": f"diff_{name}",
                                                      "p_holm": f"p_holm_{name}"})
    out = orig.merge(v, on=KEY, how="left")
    out[f"kept_{name}"] = ((out[f"p_holm_{name}"] < 0.05)
                           & (np.sign(out[f"diff_{name}"]) == np.sign(out["diff"])))
    out[f"new_{name}"] = (~out["sig"]) & (out[f"p_holm_{name}"] < 0.05)
    return out


def main() -> None:
    # Testbed A: main experiment, closed loop, two sessions.
    ra = pd.read_csv(A_DIR / "run_metrics.csv")
    ra = ra[ra["config"].isin(MAIN) & (ra["generator"] == "locust")
            & ra["batch"].isin(["main", "revision1"])]
    warned = warned_runs(REPO / "results" / "raw")
    a = comparisons(ra, "welch")
    a["sig"] = a["p_holm"] < 0.05
    a = retained(a, comparisons(ra[~ra["run_id"].isin(warned)], "welch"), "no_warned")
    a = retained(a, comparisons(ra, "session"), "session_adj")
    a = retained(a, comparisons(ra, "sync"), "sync_adj")
    ss = session_signs(ra)
    a = a.merge(ss, on=KEY)
    a["kept_both_sessions"] = ((np.sign(a["diff_main"]) == np.sign(a["diff"]))
                               & (np.sign(a["diff_revision1"]) == np.sign(a["diff"])))
    a["testbed"] = "A"
    a["n_warned"] = int(ra["run_id"].isin(warned).sum())

    # Testbed B: main experiment (closed loop) and the open-loop batch.
    rb_all = pd.read_csv(B_DIR / "run_metrics.csv")
    rb = rb_all[rb_all["config"].isin(MAIN) & (rb_all["batch"] == "aws_main")]
    ro = rb_all[rb_all["batch"] == "aws_open"].copy()
    ro["config"] = ro["config"].str.replace("-open", "", regex=False)
    b = comparisons(rb, "welch")
    b["sig"] = b["p_holm"] < 0.05
    b = retained(b, comparisons(rb, "sync"), "sync_adj")
    b = retained(b, comparisons(ro, "welch"), "open_loop")
    b["testbed"] = "B"
    b["n_warned"] = int(rb["run_id"].isin(warned_runs(REPO / "results" / "testbed_b" / "raw")).sum())

    allr = pd.concat([a, b], ignore_index=True)
    allr.to_csv(A_DIR / "robustness.csv", index=False)

    # Supplementary table: per testbed and metric, how many of the significant
    # comparisons are retained under each variant. Comparisons a variant cannot
    # estimate (on testbed B every steady run was fully synchronised, so the
    # synchronisation covariate is constant) are left out of its denominator.
    for t, df in (("A", a), ("B", b)):
        df["sig"] = df["sig"].astype(bool)

    def cell(df, name):
        s = df[df["sig"]]
        if f"p_holm_{name}" in s:
            s = s[s[f"p_holm_{name}"].notna()]
        return f"{int(s[f'kept_{name}'].sum())}/{len(s)}" if len(s) else "--"

    def same_sign(df, name):
        s = df[df["sig"] & df[f"diff_{name}"].notna()]
        return f"{int((np.sign(s[f'diff_{name}']) == np.sign(s['diff'])).sum())}/{len(s)}"

    def new(df, col):
        return int(df[col].sum())

    lines = ["% Generated by analysis/robustness.py. Do not edit by hand.",
             "\\begin{tabular}{@{}llrrrrrrr@{}}", "\\toprule",
             " & & & \\multicolumn{3}{c}{Sessions and warned run} & "
             "\\multicolumn{3}{c}{Arrival process} \\\\",
             "\\cmidrule(lr){4-6}\\cmidrule(lr){7-9}",
             " & & & Without & Session- & Same sign & Sync- & \\multicolumn{2}{c}{Open loop} \\\\",
             "Testbed & Metric & Sig. & warned run & adjusted & in both & adjusted & "
             "same sign & sig. \\\\", "\\midrule"]
    for t, df in (("A", a), ("B", b)):
        for m in METRICS + ["all"]:
            d = df if m == "all" else df[df["metric"] == m]
            lab = "All metrics" if m == "all" else METRIC_LABEL[m]
            if t == "A":
                row = [t, lab, str(int(d["sig"].sum())), cell(d, "no_warned"),
                       cell(d, "session_adj"), cell(d, "both_sessions"),
                       cell(d, "sync_adj"), "--", "--"]
            else:
                row = [t, lab, str(int(d["sig"].sum())), "--", "--", "--",
                       cell(d, "sync_adj"), same_sign(d, "open_loop"), cell(d, "open_loop")]
            if m == "all":
                row = [f"\\textbf{{{c}}}" if i > 0 else c for i, c in enumerate(row)]
                lines.append("\\midrule")
            lines.append(" & ".join(row) + " \\\\")
        if t == "A":
            lines.append("\\midrule")
    lines += ["\\bottomrule", "\\end{tabular}"]
    (TABLES / "robustness.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")

    for t, df in (("A", a), ("B", b)):
        s = df[df["sig"]]
        print(f"testbed {t}: {len(s)} significant of {len(df)}; warned runs {df['n_warned'].iloc[0]}")
        for col in [c for c in df.columns if c.startswith("kept_")]:
            print(f"  {col:22s} {int(s[col].sum())}/{len(s)}  new: "
                  f"{new(df, col.replace('kept_', 'new_')) if col.replace('kept_', 'new_') in df else '-'}")
    print((TABLES / "robustness.tex").read_text())


if __name__ == "__main__":
    main()
