"""Statistical comparisons and the revision-1 tables (run after analyze.py).

Inputs:  results/processed/run_metrics.csv
Outputs: results/processed/comparisons.csv   every pairwise comparison
         results/processed/batch_check.csv   original runs (r1-r3) vs added runs (r4-r5)
         paper/tables/stats.tex              pairwise tests, main configurations
         paper/tables/sla_sensitivity.tex    SLA violations at other thresholds
         paper/tables/ofat.tex               one-factor-at-a-time study (bursty)
         paper/tables/extra.tex              graceful termination, 8-pod baseline,
                                             open-loop generator

Every comparison reports the difference in means with a Welch 95% confidence
interval, Welch's t-test, an exact permutation test and Hedges' g. p-values are
Holm-adjusted within each family (one workload x one metric). With five runs
per group the tests detect only large effects, so the tables report the
intervals, not only the p-values.

Usage:  python analysis/stats.py
"""

import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stats_util import bh, hedges_g, holm, mean_ci95, min_detectable_d, permutation_p, welch  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "results" / "processed"
TABLES = REPO / "paper" / "tables"

MAIN = ["fixed", "default", "responsive", "balanced"]
WORKLOADS = ["steady", "bursty", "periodic"]
OFAT = ["ofat-target50", "ofat-target65", "ofat-down60", "ofat-up2"]
LABEL = {
    "fixed": "Fixed", "default": "Default", "responsive": "Responsive", "balanced": "Balanced",
    "fixed8": "Fixed-8", "responsive-drain": "Responsive + drain",
    "ofat-target50": "Target 50\\%", "ofat-target65": "Target 65\\%",
    "ofat-down60": "Down window 60\\,s", "ofat-up2": "Up 2 pods/15\\,s",
}
METRICS = ["sla_violation_pct", "lat_p95_ms", "lat_p95_all_ms", "failure_pct", "pod_seconds",
           "goodput_rps"]


def compare(runs: pd.DataFrame, a: str, b: str, workload: str, metric: str) -> dict:
    x = runs[(runs["config"] == a) & (runs["workload"] == workload)][metric].dropna()
    y = runs[(runs["config"] == b) & (runs["workload"] == workload)][metric].dropna()
    row = {"workload": workload, "metric": metric, "a": a, "b": b, "n_a": len(x), "n_b": len(y),
           "mean_a": x.mean(), "mean_b": y.mean()}
    if len(x) >= 2 and len(y) >= 2:
        w = welch(x, y)
        row.update({"diff": w["diff"], "ci_lo": w["ci_lo"], "ci_hi": w["ci_hi"],
                    "p_welch": w["p"], "p_perm": permutation_p(x, y), "g": hedges_g(x, y)})
        # Revision 2: smallest difference these run counts detect (alpha 0.05,
        # power 0.8), standardised and in the metric's units (pooled SD).
        sd = np.sqrt(((len(x) - 1) * x.var(ddof=1) + (len(y) - 1) * y.var(ddof=1))
                     / (len(x) + len(y) - 2))
        d = min_detectable_d(len(x), len(y))
        row.update({"sd_pooled": sd, "mde_d": d, "mde": d * sd})
    return row


def global_corrections(comp: pd.DataFrame) -> pd.DataFrame:
    """Revision 2: Holm and Benjamini-Hochberg across every reported comparison.

    The per-family Holm values (one workload x one metric) stay in the
    *_holm columns; *_holm_all controls the family-wise error rate over all
    comparisons of the study, and *_bh_all the false discovery rate."""
    comp = comp.copy()
    for col in ("p_welch", "p_perm"):
        valid = comp[col].notna()
        comp.loc[valid, col + "_holm_all"] = holm(comp.loc[valid, col].tolist())
        comp.loc[valid, col + "_bh_all"] = bh(comp.loc[valid, col].tolist())
    return comp


def family(rows: list[dict]) -> list[dict]:
    """Holm-adjust the p-values of one family of comparisons."""
    for key in ("p_welch", "p_perm"):
        ps = [r.get(key, np.nan) for r in rows]
        valid = [i for i, p in enumerate(ps) if not np.isnan(p)]
        adj = holm([ps[i] for i in valid]) if valid else []
        for i, v in zip(valid, adj):
            rows[i][key + "_holm"] = v
    return rows


def fmt_ci(r: dict, digits: int = 1) -> str:
    if "diff" not in r or np.isnan(r.get("diff", np.nan)):
        return "--"
    return (f"{r['diff']:+.{digits}f} [{r['ci_lo']:+.{digits}f}, {r['ci_hi']:+.{digits}f}]"
            .replace("-", "$-$"))


def fmt_p(p: float) -> str:
    if p is None or np.isnan(p):
        return "--"
    return "$<$0.001" if p < 0.001 else f"{p:.3f}"


def cell(runs: pd.DataFrame, config: str, workload: str, metric: str, digits: int = 1) -> str:
    x = runs[(runs["config"] == config) & (runs["workload"] == workload)][metric].dropna()
    if x.empty:
        return "--"
    return f"{x.mean():.{digits}f}"


def main_comparisons(runs: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for w in WORKLOADS:
        for metric in METRICS:
            fam = [compare(runs, a, b, w, metric) for a, b in itertools.combinations(MAIN, 2)]
            rows += family(fam)
    return pd.DataFrame(rows)


def write_stats_table(comp: pd.DataFrame) -> None:
    # Revision 3: Hedges' g next to each difference, so that practical size
    # and statistical significance can be read separately.
    def fmt_g(r: dict) -> str:
        g = r.get("g", np.nan)
        return "--" if g is None or np.isnan(g) else f"{g:+.1f}".replace("-", "$-$")

    lines = ["\\begin{tabular}{llrrrrrr}", "\\toprule",
             "Workload & Comparison & $\\Delta$ SLA viol.\\ (pp) [95\\% CI] & $g$ & "
             "$p_\\mathrm{Holm}$ & $\\Delta$ pod-s [95\\% CI] & $g$ & $p_\\mathrm{Holm}$ \\\\"]
    for w in WORKLOADS:
        lines.append("\\midrule")
        for i, (a, b) in enumerate(itertools.combinations(MAIN, 2)):
            def get(metric):
                sel = comp[(comp["workload"] == w) & (comp["metric"] == metric)
                           & (comp["a"] == a) & (comp["b"] == b)]
                return sel.iloc[0].to_dict()
            s, c = get("sla_violation_pct"), get("pod_seconds")
            label = w.capitalize() if i == 0 else ""
            lines.append(f"{label} & {LABEL[b]} vs {LABEL[a]} & {fmt_ci(s)} & {fmt_g(s)} & "
                         f"{fmt_p(s.get('p_welch_holm'))} & {fmt_ci(c, 0)} & {fmt_g(c)} & "
                         f"{fmt_p(c.get('p_welch_holm'))} \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    (TABLES / "stats.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_sla_table(runs: pd.DataFrame) -> None:
    cols = [("sla_viol_150_pct", "150"), ("sla_viol_200_pct", "200"),
            ("sla_violation_pct", "250"), ("sla_viol_300_pct", "300"),
            ("sla_viol_400_pct", "400"), ("sla_viol_500_pct", "500")]
    lines = ["\\begin{tabular}{ll" + "r" * len(cols) + "}", "\\toprule",
             " & & \\multicolumn{" + str(len(cols)) + "}{c}{SLA threshold (ms)} \\\\",
             "\\cmidrule(l){3-" + str(len(cols) + 2) + "}",
             "Workload & Config. & " + " & ".join(c[1] for c in cols) + " \\\\"]
    for w in WORKLOADS:
        lines.append("\\midrule")
        for i, cfg in enumerate(MAIN):
            label = w.capitalize() if i == 0 else ""
            lines.append(f"{label} & {LABEL[cfg]} & "
                         + " & ".join(cell(runs, cfg, w, c) for c, _ in cols) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    (TABLES / "sla_sensitivity.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")


def mean_pm_ci(runs, config, workload, metric, digits=1) -> str:
    x = runs[(runs["config"] == config) & (runs["workload"] == workload)][metric].dropna()
    if x.empty:
        return "--"
    if len(x) < 3:  # a t-interval from two runs is too wide to be useful: show the range
        if len(x) == 1 or x.min() == x.max():
            return f"{x.mean():.{digits}f}"
        return f"{x.mean():.{digits}f} ({x.min():.{digits}f}--{x.max():.{digits}f})"
    m, lo, hi = mean_ci95(x)
    return f"{m:.{digits}f} $\\pm$ {(hi - lo) / 2:.{digits}f}"


def write_ofat_table(runs: pd.DataFrame) -> pd.DataFrame:
    metrics = [("sla_violation_pct", "SLA viol.\\ (\\%)", 1), ("lat_p95_ms", "p95 (ms)", 0),
               ("failure_pct", "Fail (\\%)", 2), ("pod_seconds", "Pod-s", 0),
               ("scale_up_delay_s", "Up delay (s)", 1)]
    rows = []
    for metric, _, _ in metrics:
        rows += family([compare(runs, "default", v, "bursty", metric) for v in OFAT])
    comp = pd.DataFrame(rows)
    lines = ["\\begin{tabular}{lr" + "r" * len(metrics) + "r}", "\\toprule",
             "Variant of Default & $n$ & " + " & ".join(m[1] for m in metrics)
             + " & $p_\\mathrm{Holm}$ (SLA) \\\\", "\\midrule"]
    for cfg in ["default"] + OFAT:
        n = len(runs[(runs["config"] == cfg) & (runs["workload"] == "bursty")])
        cells = [mean_pm_ci(runs, cfg, "bursty", m, d) for m, _, d in metrics]
        if cfg == "default":
            p = "--"
        else:
            sel = comp[(comp["metric"] == "sla_violation_pct") & (comp["b"] == cfg)]
            p = fmt_p(sel.iloc[0].get("p_welch_holm")) if not sel.empty else "--"
        name = "Default (80\\%, built-in behaviour)" if cfg == "default" else LABEL[cfg]
        lines.append(f"{name} & {n} & " + " & ".join(cells) + f" & {p} \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    (TABLES / "ofat.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return comp


def write_extra_table(runs: pd.DataFrame) -> pd.DataFrame:
    """Graceful termination, cost-matched fixed baseline and open-loop check."""
    metrics = [("sla_violation_pct", "SLA viol.\\ (\\%)", 1), ("lat_p95_all_ms", "p95$^{*}$ (ms)", 0),
               ("failures", "Failed req.", 1), ("pod_seconds", "Pod-s", 0),
               ("offered_pct", "Offered (\\%)", 1)]
    head = ["\\begin{tabular}{lllr" + "r" * len(metrics) + "}", "\\toprule",
            "Study & Workload & Config. & $n$ & " + " & ".join(m[1] for m in metrics) + " \\\\"]
    lines, comps = list(head), []

    def block(study: str, pairs: list[tuple[str, str]]) -> None:
        lines.append("\\midrule")
        first = True
        for w, cfg in pairs:
            n = len(runs[(runs["config"] == cfg) & (runs["workload"] == w)])
            if n == 0:
                continue
            cells = [mean_pm_ci(runs, cfg, w, m, d) for m, _, d in metrics]
            label = study if first else ""
            first = False
            name = LABEL.get(cfg, LABEL.get(cfg.replace("-open", ""), cfg))
            lines.append(f"{label} & {w.capitalize()} & {name} & {n} & " + " & ".join(cells)
                         + " \\\\")

    block("Graceful termination",
          [(w, c) for w in WORKLOADS for c in ("responsive", "responsive-drain")])
    for metric in ("failures", "failure_pct", "sla_violation_pct", "lat_p95_all_ms", "pod_seconds"):
        comps += family([compare(runs, "responsive", "responsive-drain", w, metric)
                         for w in WORKLOADS])
    block("Cost-matched baseline", [(w, "fixed8") for w in WORKLOADS])
    for metric in ("sla_violation_pct", "lat_p95_ms", "pod_seconds"):
        for w in WORKLOADS:
            comps += family([compare(runs, "fixed8", c, w, metric)
                             for c in ("default", "responsive", "balanced")])
    block("Open-loop generator (bursty)", [("bursty", f"{c}-open") for c in MAIN])
    for metric in ("sla_violation_pct", "lat_p95_all_ms", "failure_pct", "offered_pct"):
        comps += [compare(runs, c, f"{c}-open", "bursty", metric) for c in MAIN]
    lines += ["\\bottomrule", "\\end{tabular}"]
    (TABLES / "extra.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return pd.DataFrame(comps)


def batch_check(runs: pd.DataFrame) -> pd.DataFrame:
    """Do the added runs (r4, r5) differ from the original ones (r1-r3)?"""
    rows = []
    sub = runs[runs["config"].isin(MAIN) & (runs["generator"] == "locust")]
    for (cfg, w), g in sub.groupby(["config", "workload"]):
        old, new = g[g["batch"] == "main"], g[g["batch"] == "revision1"]
        if len(old) and len(new):
            rows.append({"config": cfg, "workload": w, "n_old": len(old), "n_new": len(new),
                         "sla_old": old["sla_violation_pct"].mean(),
                         "sla_new": new["sla_violation_pct"].mean(),
                         "within_old_range": bool(old["sla_violation_pct"].min() - 1e-9
                                                  <= new["sla_violation_pct"].mean()
                                                  <= old["sla_violation_pct"].max() + 1e-9),
                         "p95_old": old["lat_p95_ms"].mean(), "p95_new": new["lat_p95_ms"].mean(),
                         "p_welch": (welch(old["sla_violation_pct"], new["sla_violation_pct"])["p"]
                                     if len(old) >= 2 and len(new) >= 2 else np.nan)})
    df = pd.DataFrame(rows)
    if len(df):
        valid = df["p_welch"].notna()
        df.loc[valid, "p_welch_holm"] = holm(df.loc[valid, "p_welch"].tolist())
    return df


def main() -> None:
    runs = pd.read_csv(OUT / "run_metrics.csv")
    if "generator" not in runs.columns:
        sys.exit("run_metrics.csv is from an older analyze.py; run analysis/analyze.py first.")
    main_runs = runs[runs["config"].isin(MAIN) & (runs["generator"] == "locust")]
    TABLES.mkdir(parents=True, exist_ok=True)
    comp = main_comparisons(main_runs)
    write_stats_table(comp)
    write_sla_table(main_runs)
    ofat = write_ofat_table(runs)
    extra = write_extra_table(runs)
    allc = global_corrections(pd.concat([comp.assign(study="main"), ofat.assign(study="ofat"),
                                         extra.assign(study="extra")]))
    allc.to_csv(OUT / "comparisons.csv", index=False)
    batch_check(runs).to_csv(OUT / "batch_check.csv", index=False)
    n = main_runs.groupby(["config", "workload"]).size()
    print(f"main cells: n = {n.min()}..{n.max()} runs; tables written to "
          f"{TABLES.relative_to(REPO)}")


if __name__ == "__main__":
    main()
