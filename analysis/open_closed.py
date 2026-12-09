"""Open- versus closed-loop generator in the supplementary experiments
(revision 5, co-author's point 2; analysis fixed in docs/revision4.md before
any run).

Trace (NASA-HTTP, testbed B): Fixed, Default, Responsive, Balanced and
Predictive with each generator, runs 1-10.
  closed loop: Locust, aws_trace runs 1-3 and r4_explore runs 4-10
  open loop:   r5_open_trace (<config>-open-even), runs 1-10
Factorial (bursty, testbed B): the eight corners of the 2x2x2 design.
  closed loop: aws_factorial runs 1-5
  open loop:   r5_open_factorial (<corner>-open-even), runs 1-5

For each workload and generator: mean and 95% CI of SLA violations, p95*,
failed requests and pod-seconds per configuration; the ranking of the
configurations by violations; every pair of configurations compared within a
generator (Welch, Holm over the pairs of a metric and generator). Per
configuration, open against closed (Welch, Holm over the configurations of a
metric). For the factorial, the main effects and interactions are fitted per
generator exactly as in factorial.py, and each effect is compared between the
generators (difference of the two estimates, t-test with Welch-Satterthwaite
degrees of freedom, Holm over the seven terms of a metric).

Inputs:  <HPA_OUT>/run_metrics.csv (default results/testbed_b/processed)
Outputs: <HPA_OUT>/open_closed_cells.csv, open_closed_pairs.csv,
         open_closed_generator.csv, open_closed_factorial.csv,
         paper/tables/open_closed_trace.tex, open_closed_factorial.tex

Usage:  python analysis/open_closed.py
"""

import itertools
import math
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from factorial import LABEL as FX_LABEL, TERMS, coded, fit  # noqa: E402
from stats_util import holm, mean_ci95, t_sf2, welch  # noqa: E402

REPO = HERE.parent
OUT = REPO / os.environ.get("HPA_OUT", "results/testbed_b/processed")
# Until the final re-analysis of all testbed-B runs, the run metrics of the
# new batches can be read from a separate file (HPA_RUNS).
RUNS = Path(os.environ["HPA_RUNS"]) if "HPA_RUNS" in os.environ else OUT / "run_metrics.csv"
TABLES = REPO / "paper" / "tables"
SUFFIX = "-open-even"
TRACE_CONFIGS = ["fixed", "default", "responsive", "balanced", "predictive"]
NAME = {"fixed": "Fixed", "default": "Default", "responsive": "Responsive",
        "balanced": "Balanced", "predictive": "Predictive"}
METRICS = [("sla_violation_pct", "Viol. (\\%)", 1), ("lat_p95_all_ms", "p95$^{*}$ (ms)", 0),
           ("failure_pct", "Failed (\\%)", 2), ("failures", "Failed req.", 1),
           ("pod_seconds", "Pod-s", 0)]
TRACE_TABLE = ["sla_violation_pct", "lat_p95_all_ms", "pod_seconds"]  # columns of the table


def select(runs: pd.DataFrame) -> pd.DataFrame:
    """The runs fixed in advance for both experiments, labelled by generator
    and by the base configuration name."""
    r = runs.copy()
    r["base"] = r["config"].str.replace(SUFFIX, "", regex=False)
    trace_closed = r[(r["workload"] == "trace") & r["config"].isin(TRACE_CONFIGS)
                     & (((r["batch"] == "aws_trace") & r["rep"].between(1, 3))
                        | ((r["batch"] == "r4_explore") & r["rep"].between(4, 10)))]
    trace_open = r[(r["batch"] == "r5_open_trace") & r["rep"].between(1, 10)]
    fx_closed = r[(r["batch"] == "aws_factorial") & r["rep"].between(1, 5)]
    fx_open = r[(r["batch"] == "r5_open_factorial") & r["rep"].between(1, 5)]
    parts = []
    for df, exp, gen in [(trace_closed, "trace", "closed"), (trace_open, "trace", "open"),
                         (fx_closed, "factorial", "closed"), (fx_open, "factorial", "open")]:
        df = df.assign(experiment=exp, gen=gen)
        parts.append(df)
    sel = pd.concat(parts, ignore_index=True)
    # Every closed-loop run must come from Locust and every open-loop run from
    # the open-loop generator; anything else is an error in the selection.
    bad = sel[((sel["gen"] == "closed") & (sel["generator"] != "locust"))
              | ((sel["gen"] == "open") & (sel["generator"] == "locust"))]
    if not bad.empty:
        sys.exit(f"generator mismatch in {len(bad)} runs: {bad['run_id'].tolist()[:5]}")
    return sel


def cells(sel: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (exp, gen, base), g in sel.groupby(["experiment", "gen", "base"]):
        row = {"experiment": exp, "gen": gen, "config": base, "n": len(g)}
        for m, _, _ in METRICS:
            mean, lo, hi = mean_ci95(g[m].dropna())
            row.update({m: mean, f"{m}_lo": lo, f"{m}_hi": hi, f"{m}_sd": g[m].std(ddof=1)})
        # Validity of the comparison: the load offered, the share of each
        # second's requests in its busiest 100 ms, and the worst single run.
        row.update({"offered_pct": g["offered_pct"].mean(),
                    "arrival_sync_pct": g["arrival_sync_pct"].mean(),
                    "sla_violation_pct_max_run": g["sla_violation_pct"].max(),
                    # Requests that violated the SLA, and how many of them failed.
                    "violating_requests": (g["sla_violation_pct"] / 100 * g["requests"]).sum(),
                    "failed_requests": g["failures"].sum(),
                    "pods_ready_max": g["pods_ready_max"].max()})
        rows.append(row)
    c = pd.DataFrame(rows)
    c["rank_viol"] = c.groupby(["experiment", "gen"])["sla_violation_pct"].rank(method="min")
    return c


def pairs(sel: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (exp, gen), g in sel.groupby(["experiment", "gen"]):
        configs = sorted(g["base"].unique())
        for m, _, _ in METRICS:
            block = []
            for a, b in itertools.combinations(configs, 2):
                xa, xb = g.loc[g["base"] == a, m].dropna(), g.loc[g["base"] == b, m].dropna()
                w = welch(xa, xb)
                block.append({"experiment": exp, "gen": gen, "metric": m, "a": a, "b": b,
                              "mean_a": xa.mean(), "mean_b": xb.mean(), "diff": w["diff"],
                              "ci_lo": w["ci_lo"], "ci_hi": w["ci_hi"], "p_welch": w["p"]})
            for r, ph in zip(block, holm([r["p_welch"] for r in block])):
                r["p_welch_holm"] = ph
            rows += block
    return pd.DataFrame(rows)


def generator_effect(sel: pd.DataFrame) -> pd.DataFrame:
    """Per configuration: open loop minus closed loop."""
    rows = []
    for exp, g in sel.groupby("experiment"):
        for m, _, _ in METRICS:
            block = []
            for base in sorted(g["base"].unique()):
                xc = g.loc[(g["base"] == base) & (g["gen"] == "closed"), m].dropna()
                xo = g.loc[(g["base"] == base) & (g["gen"] == "open"), m].dropna()
                if xc.empty or xo.empty:
                    continue
                w = welch(xc, xo)
                block.append({"experiment": exp, "config": base, "metric": m,
                              "n_closed": len(xc), "n_open": len(xo), "closed": xc.mean(),
                              "open": xo.mean(), "diff": w["diff"], "ci_lo": w["ci_lo"],
                              "ci_hi": w["ci_hi"], "p_welch": w["p"]})
            for r, ph in zip(block, holm([r["p_welch"] for r in block])):
                r["p_welch_holm"] = ph
            rows += block
    return pd.DataFrame(rows)


def factorial_by_generator(sel: pd.DataFrame) -> pd.DataFrame:
    fx = sel[sel["experiment"] == "factorial"].copy()
    for k, v in fx["base"].map(coded).apply(pd.Series).items():
        fx[k] = v
    fits = {}
    for gen, g in fx.groupby("gen"):
        for m, _, _ in METRICS:
            for r in fit(g, m):
                fits[(gen, m, r["term"])] = r
    rows = []
    for m, _, _ in METRICS:
        block = []
        for term in TERMS:
            c, o = fits[("closed", m, term)], fits[("open", m, term)]
            diff = o["effect"] - c["effect"]
            se = math.hypot(c["se_effect"], o["se_effect"])
            # Welch-Satterthwaite degrees of freedom for the difference.
            num = se ** 4
            den = c["se_effect"] ** 4 / c["df"] + o["se_effect"] ** 4 / o["df"]
            df = num / den if den > 0 else float("nan")
            t = diff / se if se > 0 else float("nan")
            block.append({"metric": m, "term": term,
                          "effect_closed": c["effect"], "p_holm_closed": c["p_holm"],
                          "effect_open": o["effect"], "p_holm_open": o["p_holm"],
                          "diff": diff, "se_diff": se, "df": df,
                          "p_diff": t_sf2(t, df) if np.isfinite(t) else float("nan")})
        for r, ph in zip(block, holm([r["p_diff"] for r in block])):
            r["p_diff_holm"] = ph
        rows += block
    return pd.DataFrame(rows)


def fmt(x: float, digits: int) -> str:
    x = round(x, digits) + 0.0  # no "-0.00" after rounding
    return f"{x:.{digits}f}".replace("-", "$-$")


def write_trace_table(c: pd.DataFrame) -> None:
    t = c[c["experiment"] == "trace"]
    shown = [m for m in METRICS if m[0] in TRACE_TABLE]
    lines = ["% Generated by analysis/open_closed.py -- do not edit by hand.",
             "\\begin{tabular}{l" + "rr" * len(shown) + "}", "\\toprule",
             "& " + " & ".join(f"\\multicolumn{{2}}{{c}}{{{lab}}}" for _, lab, _ in shown)
             + " \\\\",
             "Configuration & " + " & ".join(["Closed & Open"] * len(shown)) + " \\\\",
             "\\midrule"]
    for base in TRACE_CONFIGS:
        cl = t[(t["config"] == base) & (t["gen"] == "closed")]
        op = t[(t["config"] == base) & (t["gen"] == "open")]
        if cl.empty or op.empty:
            continue
        cells_ = []
        for m, _, dg in shown:
            cells_ += [fmt(cl[m].iloc[0], dg), fmt(op[m].iloc[0], dg)]
        lines.append(f"{NAME[base]} & " + " & ".join(cells_) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    (TABLES / "open_closed_trace.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_factorial_table(f: pd.DataFrame) -> None:
    show = [("sla_violation_pct", "Violations (pp)", 2), ("pod_seconds", "Pod-seconds", 0)]

    def p_fmt(p):
        return "$<$0.001" if p < 0.001 else f"{p:.3f}"

    lines = ["% Generated by analysis/open_closed.py -- do not edit by hand.",
             "\\begin{tabular}{l" + "rrr" * len(show) + "}", "\\toprule",
             "& " + " & ".join(f"\\multicolumn{{3}}{{c}}{{{lab}}}" for _, lab, _ in show) + " \\\\",
             "Term & " + " & ".join(["Closed & Open & $p_{\\mathrm{Holm}}$"] * len(show))
             + " \\\\", "\\midrule"]
    for term in TERMS:
        cells_ = []
        for m, _, dg in show:
            r = f[(f["metric"] == m) & (f["term"] == term)].iloc[0]
            ec, eo = fmt(r["effect_closed"], dg), fmt(r["effect_open"], dg)
            if r["p_holm_closed"] < 0.05:
                ec = f"\\textbf{{{ec}}}"
            if r["p_holm_open"] < 0.05:
                eo = f"\\textbf{{{eo}}}"
            cells_ += [ec, eo, p_fmt(r["p_diff_holm"])]
        lines.append(f"{FX_LABEL[term]} & " + " & ".join(cells_) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    (TABLES / "open_closed_factorial.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    runs = pd.read_csv(RUNS, low_memory=False)
    sel = select(runs)
    n = sel.groupby(["experiment", "gen", "base"]).size()
    print("runs per cell:\n" + n.to_string())
    c, p, g, f = cells(sel), pairs(sel), generator_effect(sel), factorial_by_generator(sel)
    c.to_csv(OUT / "open_closed_cells.csv", index=False)
    p.to_csv(OUT / "open_closed_pairs.csv", index=False)
    g.to_csv(OUT / "open_closed_generator.csv", index=False)
    f.to_csv(OUT / "open_closed_factorial.csv", index=False)
    TABLES.mkdir(parents=True, exist_ok=True)
    write_trace_table(c)
    write_factorial_table(f)
    pd.set_option("display.width", 200)
    cols = ["experiment", "gen", "config", "n", "sla_violation_pct", "sla_violation_pct_lo",
            "sla_violation_pct_hi", "lat_p95_all_ms", "failure_pct", "pod_seconds", "rank_viol"]
    print(c[cols].round(2).to_string(index=False))
    print("\nsignificant pairs within a generator (Welch, Holm):")
    print(p[p["p_welch_holm"] < 0.05].round(3).to_string(index=False))
    print("\nopen minus closed per configuration:")
    print(g.round(3).to_string(index=False))
    print("\nfactorial effects by generator:")
    print(f.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
