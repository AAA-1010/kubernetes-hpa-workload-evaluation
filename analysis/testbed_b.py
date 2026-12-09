"""Testbed B (revision 2): statistics of the main experiment and comparison
with testbed A (run after analyze.py on both testbeds).

Inputs:  results/testbed_b/processed/run_metrics.csv   testbed B, per run
         results/processed/run_metrics.csv             testbed A, per run
         results/processed/comparisons.csv             testbed A, pairwise tests
Outputs: results/testbed_b/processed/comparisons.csv   testbed B, pairwise tests
                                                       (same method as stats.py)
         results/testbed_b/processed/a_vs_b.csv        every main comparison on
                                                       both testbeds, classified
         results/testbed_b/processed/cost_per_request.csv
                                                       CPU time per request

The comparison of the testbeds uses the main experiment only (four
configurations, three workloads, closed-loop generator): the same six pairwise
comparisons per workload and metric, tested in the same way on each testbed
(Welch's t-test, Holm within each family of six). For every comparison the
outcome on each testbed is "a lower", "b lower" (significant after Holm) or
"no difference" (not significant), and the two outcomes are classed as
  same       : the same significant direction on both testbeds,
  opposite   : significant on both in opposite directions,
  only A     : significant on testbed A only,
  only B     : significant on testbed B only,
  neither    : significant on neither.
"Only A" or "only B" is not evidence that the effect is absent on the other
testbed (five runs per group on A, ten on B).

Usage:  python analysis/testbed_b.py
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from batches import study_runs  # noqa: E402
from stats import MAIN, global_corrections, main_comparisons  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
A_DIR = REPO / "results" / "processed"
B_DIR = REPO / "results" / "testbed_b" / "processed"
ALPHA = 0.05
METRICS = ["sla_violation_pct", "lat_p95_ms", "lat_p95_all_ms", "failure_pct", "pod_seconds",
           "goodput_rps"]


def outcome(p_holm: float, diff: float) -> str:
    if pd.isna(p_holm) or p_holm >= ALPHA:
        return "no difference"
    return "b lower" if diff < 0 else "a lower"


def classify(oa: str, ob: str) -> str:
    sig_a, sig_b = oa != "no difference", ob != "no difference"
    if sig_a and sig_b:
        return "same" if oa == ob else "opposite"
    if sig_a:
        return "only A"
    if sig_b:
        return "only B"
    return "neither"


def main_runs(path: Path, batches: list[str]) -> pd.DataFrame:
    """Main-experiment runs: the four main configurations, the closed-loop
    generator and the three workloads of the main design. On testbed A they
    come from two sessions (batches "main" and "revision1")."""
    runs = pd.read_csv(path)
    return runs[runs["config"].isin(MAIN) & (runs["generator"] == "locust")
                & runs["workload"].isin(["steady", "bursty", "periodic"])
                & runs["batch"].isin(batches)]


def cost_per_request(runs: pd.DataFrame, testbed: str) -> pd.DataFrame:
    """Mean CPU time per request (ms): mean CPU cores used / requests per second."""
    r = runs.assign(cpu_ms_per_req=1000 * runs["cpu_cores_mean"] / runs["throughput_rps"])
    g = r.groupby("workload")["cpu_ms_per_req"].agg(["mean", "std", "count"]).reset_index()
    return g.assign(testbed=testbed)


def main() -> None:
    b_runs = main_runs(B_DIR / "run_metrics.csv", ["aws_main"])
    a_runs = main_runs(A_DIR / "run_metrics.csv", ["main", "revision1"])
    for t, r in (("A", a_runs), ("B", b_runs)):
        n = r.groupby(["config", "workload"]).size()
        print(f"testbed {t}: {len(r)} main runs, {n.min()}-{n.max()} per cell")

    comp_b = main_comparisons(b_runs)
    comp_b = comp_b[comp_b["metric"].isin(METRICS)]
    comp_b = global_corrections(comp_b.assign(study="main"))
    comp_b.to_csv(B_DIR / "comparisons.csv", index=False)

    comp_a = pd.read_csv(A_DIR / "comparisons.csv")
    comp_a = comp_a[(comp_a["study"] == "main") & comp_a["metric"].isin(METRICS)]
    key = ["workload", "metric", "a", "b"]
    m = comp_a.merge(comp_b, on=key, suffixes=("_A", "_B"))
    if len(m) != len(comp_b):
        raise SystemExit(f"A and B comparisons do not match ({len(m)} of {len(comp_b)})")
    for t in ("A", "B"):
        m[f"outcome_{t}"] = [outcome(p, d) for p, d in zip(m[f"p_welch_holm_{t}"], m[f"diff_{t}"])]
    m["agreement"] = [classify(a, b) for a, b in zip(m["outcome_A"], m["outcome_B"])]
    cols = key + ["mean_a_A", "mean_b_A", "diff_A", "p_welch_holm_A", "outcome_A",
                  "mean_a_B", "mean_b_B", "diff_B", "p_welch_holm_B", "outcome_B", "agreement"]
    m[cols].to_csv(B_DIR / "a_vs_b.csv", index=False)

    cpr = pd.concat([cost_per_request(a_runs, "A"), cost_per_request(b_runs, "B")])
    cpr.to_csv(B_DIR / "cost_per_request.csv", index=False)

    print(m.groupby(["metric", "agreement"]).size().unstack(fill_value=0).to_string())
    print(cpr.round(2).to_string(index=False))

    all_b = study_runs(pd.read_csv(B_DIR / "run_metrics.csv"))
    extra = extra_comparisons(all_b)
    extra.to_csv(B_DIR / "comparisons_extra.csv", index=False)
    print(extra[["study", "workload", "a", "b", "metric", "mean_a", "mean_b", "p_welch_holm"]]
          .round(3).to_string(index=False))
    write_main_table(all_b, pd.read_csv(A_DIR / "run_metrics.csv"))
    write_extra_table(all_b)


EXTRA_METRICS = ["sla_violation_pct", "lat_p95_all_ms", "failures", "pod_seconds"]
WORKLOADS = ["steady", "bursty", "periodic"]


def extra_comparisons(runs: pd.DataFrame) -> pd.DataFrame:
    """Comparisons of the supplementary batches of testbed B, planned before
    the data were seen. Each family is one study, one workload and one metric,
    Holm-adjusted; corrections over all of them are added as in stats.py.
      predictive : forecast-based controller against each main configuration
      fixed8     : eight fixed pods against each HPA configuration
      drain      : Responsive with graceful termination against Responsive
      open       : open-loop generator against closed loop, per configuration
      slow       : slow-starting application against the normal one, per HPA
                   configuration (bursty)
      slow-alt   : with the slow start, the forecast-based controller against
                   Default, and Responsive with graceful termination against
                   Responsive
      io, mem    : each HPA configuration against four fixed pods (bursty)
      predictive60 : revision 4, the forecast-based controller with a 60 s
                   horizon (r4_predictive) against each main configuration
                   and against the 30 s horizon, per workload
      predictive90 : revision 4, with the slow start, the 90 s horizon against
                   Default and against the 30 s horizon (bursty)
    The 60-minute runs (two per configuration) and the trace runs (three per
    configuration) are reported descriptively only."""
    from stats import compare, family  # noqa: E402
    plans = []
    for w in WORKLOADS:
        plans.append(("predictive", w, [("predictive", c) for c in MAIN]))
        plans.append(("fixed8", w, [("fixed8", c) for c in MAIN[1:]]))
        plans.append(("drain", w, [("responsive-drain", "responsive")]))
        plans.append(("open", w, [(f"{c}-open", c) for c in MAIN]))
        plans.append(("predictive60", w, [("predictive-h60", c) for c in MAIN + ["predictive"]]))
    plans.append(("slow", "bursty", [(f"{c}-slow", c) for c in MAIN[1:]]))
    plans.append(("slow-alt", "bursty", [("predictive-slow", "default-slow"),
                                         ("responsive-drain-slow", "responsive-slow")]))
    plans.append(("predictive90", "bursty", [("predictive-slow-h90", "default-slow"),
                                             ("predictive-slow-h90", "predictive-slow")]))
    for ep in ("io", "mem"):
        plans.append((ep, "bursty", [(f"{c}-{ep}", f"fixed-{ep}") for c in MAIN[1:]]))
    main_b = runs[(runs["batch"] != "aws_main") | runs["config"].isin(MAIN)]
    rows = []
    for study, w, pairs in plans:
        for metric in EXTRA_METRICS:
            fam = [compare(main_b, a, b, w, metric) for a, b in pairs]
            rows += [dict(r, study=study) for r in family(fam)]
    return global_corrections(pd.DataFrame(rows))


def lowest(values: list, digits: int) -> set:
    """Indices of the lowest value at the printed precision (ties included);
    the tables print these in bold."""
    r = [round(float(v), digits) if pd.notna(v) else None for v in values]
    ok = [v for v in r if v is not None]
    if not ok:
        return set()
    m = min(ok)
    return {i for i, v in enumerate(r) if v == m}


def bf(text: str, bold: bool) -> str:
    return f"\\textbf{{{text}}}" if bold else text


def fmt_mean_ci(x: pd.Series, digits: int, bold: bool = False) -> str:
    from stats_util import mean_ci95  # noqa: E402
    x = x.dropna()
    if len(x) < 2:
        return bf(f"{x.mean():.{digits}f}", bold)
    m, lo, hi = mean_ci95(x)
    return f"{bf(f'{m:.{digits}f}', bold)} $\\pm$ {(hi - lo) / 2:.{digits}f}"


NAMES = {"fixed": "Fixed", "default": "Default", "responsive": "Responsive",
         "balanced": "Balanced", "predictive": "Predictive", "fixed8": "Fixed-8",
         "responsive-drain": "Resp.\\ + drain", "predictive-h90": "Predictive, 90\\,s"}


def nice(config: str) -> str:
    base = config
    for suffix in ("-open", "-io", "-mem", "-slow"):
        base = base.replace(suffix, "")
    return NAMES.get(base, base)


def write_main_table(b: pd.DataFrame, a: pd.DataFrame) -> None:
    """Main experiment on testbed B (mean and 95% CI half-width, ten runs),
    with testbed A's SLA violation rate for reference. The lowest mean of
    each workload is printed in bold in every column."""
    # Revision 5 (co-author's point 4): the forecast-based controller is
    # reported here, next to the main configurations (same load, own batch:
    # aws_baselines; with a 60 s horizon: r4_predictive, once it exists).
    rows = [(c, "aws_main", NAMES[c]) for c in MAIN] + [
        ("predictive", "aws_baselines", "Predictive"),
        ("predictive-h60", "r4_predictive", "Predictive, 60\\,s")]
    rows = [r for r in rows if not b[(b["config"] == r[0]) & (b["batch"] == r[1])].empty]
    a = a[a["config"].isin(MAIN) & (a["generator"] == "locust")]
    lines = ["\\begin{tabular}{llrrrrr}", "\\toprule",
             "Workload & Config. & SLA viol.\\ (\\%) & p95$^{*}$ (ms) & Pod-s & Failed req. "
             "& A: SLA viol.\\ (\\%) \\\\", "\\midrule"]
    for i, w in enumerate(WORKLOADS):
        if i:
            lines.append("\\addlinespace")
        xs = [b[(b["config"] == c) & (b["batch"] == bt) & (b["workload"] == w)]
              for c, bt, _ in rows]
        ys = [a[(a["config"] == c) & (a["workload"] == w)] for c, _, _ in rows]
        best = {k: lowest([x[k].mean() for x in xs], d) for k, d in
                [("sla_violation_pct", 1), ("lat_p95_all_ms", 0), ("pod_seconds", 0),
                 ("failures", 1)]}
        best_a = lowest([y["sla_violation_pct"].mean() for y in ys if not y.empty], 1)
        for j, ((c, _, label), x, y) in enumerate(zip(rows, xs, ys)):
            a_sla = (bf(f"{y['sla_violation_pct'].mean():.1f}", j in best_a) if not y.empty
                     else "--")
            lines.append(" & ".join([w.capitalize() if j == 0 else "", label,
                                     fmt_mean_ci(x["sla_violation_pct"], 1,
                                                 j in best["sla_violation_pct"]),
                                     fmt_mean_ci(x["lat_p95_all_ms"], 0, j in best["lat_p95_all_ms"]),
                                     fmt_mean_ci(x["pod_seconds"], 0, j in best["pod_seconds"]),
                                     bf(f"{x['failures'].mean():.1f}", j in best["failures"]),
                                     a_sla])
                         + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    (REPO / "paper" / "tables" / "testbed_b_main.tex").write_text(
        "% Generated by analysis/testbed_b.py. Do not edit by hand.\n" + "\n".join(lines) + "\n",
        encoding="utf-8")


def write_extra_table(b: pd.DataFrame) -> None:
    """Supplementary batches of testbed B: mean of each metric (n runs). In
    groups whose rows share one workload, the lowest mean of each metric is
    printed in bold."""
    groups = [
        ("Eight fixed pods", [("fixed8", w) for w in WORKLOADS]),
        ("Graceful termination", [("responsive-drain", w) for w in WORKLOADS]),
        ("Open-loop generator (bursty)", [(f"{c}-open", "bursty") for c in MAIN]),
        ("I/O-bound requests (bursty)", [(f"{c}-io", "bursty") for c in MAIN]),
        ("Memory-bound requests (bursty)", [(f"{c}-mem", "bursty") for c in MAIN]),
        ("Slow start, 30\\,s (bursty)", [(c, "bursty") for c in
                                          ["default-slow", "responsive-slow", "balanced-slow",
                                           "responsive-drain-slow", "predictive-slow",
                                           "predictive-slow-h90"]]),
        ("NASA-HTTP trace", [(c, "trace") for c in MAIN + ["predictive"]]),
        ("60-minute bursty runs", [(c, "bursty-60") for c in MAIN]),
    ]
    lines = ["\\begin{tabular}{llrrrrr}", "\\toprule",
             "Configuration & Workload & $n$ & SLA viol.\\ (\\%) & p95$^{*}$ (ms) & Failed req. "
             "& Pod-s \\\\"]
    for title, cells in groups:
        lines += ["\\midrule", f"\\multicolumn{{7}}{{@{{}}l}}{{\\emph{{{title}}}}} \\\\"]
        xs = []
        for c, w in cells:
            x = b[(b["config"] == c) & (b["workload"] == w)]
            if c in MAIN and w in WORKLOADS:
                x = x[x["batch"] == "aws_main"]
            assert len(x), f"no runs for {c} / {w} in the supplementary table"
            xs.append(x)
        cols = [("sla_violation_pct", 1), ("lat_p95_all_ms", 0), ("failures", 1),
                ("pod_seconds", 0)]
        same_workload = len({w for _, w in cells}) == 1
        best = {k: lowest([x[k].mean() for x in xs], d) if same_workload else set()
                for k, d in cols}
        for j, ((c, w), x) in enumerate(zip(cells, xs)):
            wl = {"bursty-60": "bursty, 60\\,min"}.get(w, w)
            lines.append(" & ".join([nice(c), wl, str(len(x))]
                                    + [bf(f"{x[k].mean():.{d}f}", j in best[k]) for k, d in cols])
                         + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    (REPO / "paper" / "tables" / "testbed_b_extra.tex").write_text(
        "% Generated by analysis/testbed_b.py. Do not edit by hand.\n" + "\n".join(lines) + "\n",
        encoding="utf-8")


if __name__ == "__main__":
    np.seterr(all="ignore")
    main()
