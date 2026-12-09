"""Load generators and matched load on testbed B (revision 4, major comments 1 and 3).

The analysis was fixed in docs/revision4.md ("Generators and matched load")
before any result of these batches was looked at.

Cells: the four main configurations under the three workloads, at two loads
and with four generators.

  load      generator  batch        configuration   runs per cell
  original  locust     aws_main     <c>             10
  original  even       aws_open     <c>-open         5
  original  poisson    r4_poisson   <c>-open-poisson 5
  original  k6         r4_k6        <c>-k6           5
  matched   locust     r4_eq        <c>             10   (workloads <w>-eq)
  matched   even       r4_eq_open   <c>-open-even    5
  matched   poisson    r4_eq_open   <c>-open-poisson 5
  matched   k6         r4_k6        <c>-k6           5

"Matched" multiplies every user count by 17.3/7.7 = 2.25, the ratio of the
CPU cost per request on the two testbeds, so that the offered load in pods'
worth of requested CPU equals testbed A's. "even" and "poisson" are our
open-loop generator (workloads/openloop.py) with evenly spaced and with
Poisson arrivals; k6 2.4.0 (ramping-arrival-rate) is an established open-loop
tool driven by the same per-second schedule.

Outputs (results/testbed_b/processed/):
  gen_cells.csv        mean and 95% CI per load, generator, configuration
                       and workload
  gen_comparisons.csv  the six pairwise comparisons per workload and metric
                       within each load and generator (Welch, Holm within
                       the family of six, as stats.py)
  gen_agreement.csv    each comparison under two generators (or two loads),
                       classified as same / opposite / only first / only
                       second / neither (significant after Holm)
  eq_vs_a.csv          the matched-load comparisons against testbed A's,
                       classified as in testbed_b.py
  gen_load.csv         relative load in pods' worth of requested CPU at the
                       matched load, computed as in normalise.py
  gen_timing.csv       offered load, arrival synchronisation and the
                       open-loop generator's lag behind its schedule
and paper/tables/generators.tex.

Usage:  python analysis/generators.py      (after analyze.py and testbed_b.py)
"""

import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stats import MAIN, main_comparisons  # noqa: E402
from stats_util import mean_ci95  # noqa: E402
from testbed_b import classify, outcome  # noqa: E402

REPO = HERE.parent
OUT = REPO / os.environ.get("HPA_OUT", "results/testbed_b/processed")
RUNS = Path(os.environ["HPA_RUNS"]) if "HPA_RUNS" in os.environ else OUT / "run_metrics.csv"
RAW = REPO / "results" / "testbed_b" / "raw"
A_COMP = REPO / "results" / "processed" / "comparisons.csv"
TABLES = REPO / "paper" / "tables"

WORKLOADS = ["steady", "bursty", "periodic"]
GENERATORS = ["locust", "even", "poisson", "k6"]
LOADS = ["original", "matched"]
CELLS = {
    ("original", "locust"): ("aws_main", "", ""),
    ("original", "even"): ("aws_open", "-open", ""),
    ("original", "poisson"): ("r4_poisson", "-open-poisson", ""),
    ("original", "k6"): ("r4_k6", "-k6", ""),
    ("matched", "locust"): ("r4_eq", "", "-eq"),
    ("matched", "even"): ("r4_eq_open", "-open-even", "-eq"),
    ("matched", "poisson"): ("r4_eq_open", "-open-poisson", "-eq"),
    ("matched", "k6"): ("r4_k6", "-k6", "-eq"),
}
CELL_METRICS = ["sla_violation_pct", "lat_p95_all_ms", "lat_p95_ms", "pod_seconds", "failures",
                "failure_pct", "goodput_rps", "arrival_sync_pct", "offered_pct",
                "pods_ready_max", "cpu_util_pct_mean", "throughput_rps", "cpu_cores_mean"]
AGREE_METRICS = ["sla_violation_pct", "lat_p95_all_ms", "pod_seconds"]
# Pairs of (load, generator) whose comparisons are set against each other.
AGREE_PAIRS = [((ld, "locust"), (ld, g)) for ld in LOADS for g in ("even", "poisson", "k6")] + [
    ((ld, "even"), (ld, g)) for ld in LOADS for g in ("poisson", "k6")] + [
    (("original", g), ("matched", g)) for g in GENERATORS]
POD_REQUEST_CORES = 0.25


def select(runs: pd.DataFrame, load: str, gen: str) -> pd.DataFrame:
    """Runs of one load and generator, renamed to the main configurations and
    workloads so that stats.main_comparisons applies unchanged."""
    batch, csuf, wsuf = CELLS[(load, gen)]
    r = runs[(runs["batch"] == batch)
             & runs["config"].isin([c + csuf for c in MAIN])
             & runs["workload"].isin([w + wsuf for w in WORKLOADS])].copy()
    if csuf:
        r["config"] = r["config"].str[: -len(csuf)]
    if wsuf:
        r["workload"] = r["workload"].str[: -len(wsuf)]
    return r.assign(load=load, generator=gen)


def cells(sel: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (ld, g, c, w), x in sel.groupby(["load", "generator", "config", "workload"]):
        row = {"load": ld, "generator": g, "config": c, "workload": w, "n": len(x),
               "reps": ",".join(str(v) for v in sorted(x["rep"])),
               # Added after looking at the results (docs/revision4.md): runs in
               # which, at some sample, no pod was ready, and runs with a
               # liveness restart.
               "no_ready_runs": int((x["pods_ready_min"] == 0).sum()),
               "restart_runs": int((x["liveness_restarts"] > 0).sum())}
        for m in CELL_METRICS:
            v = x[m].dropna()
            if len(v) >= 2:
                mean, lo, hi = mean_ci95(v)
                row[m], row[m + "_ci"] = mean, (hi - lo) / 2
            else:
                row[m], row[m + "_ci"] = v.mean(), np.nan
            row[m + "_max"] = v.max()
        rows.append(row)
    return pd.DataFrame(rows)


def agreement(comp: pd.DataFrame, first, second, metrics) -> pd.DataFrame:
    key = ["workload", "metric", "a", "b"]
    x = comp[(comp["load"] == first[0]) & (comp["generator"] == first[1])
             & comp["metric"].isin(metrics)]
    y = comp[(comp["load"] == second[0]) & (comp["generator"] == second[1])
             & comp["metric"].isin(metrics)]
    m = x[key + ["mean_a", "mean_b", "diff", "p_welch_holm"]].merge(
        y[key + ["mean_a", "mean_b", "diff", "p_welch_holm"]], on=key, suffixes=("_1", "_2"))
    if len(m) != len(x) or len(m) != len(y):
        raise SystemExit(f"comparisons do not match: {first} {second}")
    o1 = [outcome(p, d) for p, d in zip(m["p_welch_holm_1"], m["diff_1"])]
    o2 = [outcome(p, d) for p, d in zip(m["p_welch_holm_2"], m["diff_2"])]
    cls = {"only A": "only first", "only B": "only second"}
    m["agreement"] = [cls.get(classify(a, b), classify(a, b)) for a, b in zip(o1, o2)]
    m["outcome_1"], m["outcome_2"] = o1, o2
    return m.assign(first=f"{first[0]}/{first[1]}", second=f"{second[0]}/{second[1]}")


def relative_load(runs: pd.DataFrame, plan: dict) -> pd.DataFrame:
    """Demand in pods' worth of requested CPU, as normalise.py, for both loads
    of testbed B (Locust runs)."""
    rows = []
    for ld in LOADS:
        sel = select(runs, ld, "locust")
        sel = sel.assign(cpu_ms=1000 * sel["cpu_cores_mean"] / sel["throughput_rps"])
        for w in WORKLOADS:
            g = sel[sel["workload"] == w]
            users = plan["workloads"][w + ("-eq" if ld == "matched" else "")].get(
                "users", plan["users"])
            lo, hi = ((users["steady"], users["steady"]) if w == "steady"
                      else (users["base"], users["peak"]))
            ms = g["cpu_ms"].mean()
            row = {"load": ld, "workload": w, "users_lo": lo, "users_hi": hi, "cpu_ms": ms,
                   "demand_lo": lo * ms / 1000 / POD_REQUEST_CORES,
                   "demand_hi": hi * ms / 1000 / POD_REQUEST_CORES}
            for c in MAIN:
                row[f"util_{c}"] = g[g["config"] == c]["cpu_util_pct_mean"].mean()
                row[f"pods_{c}"] = g[g["config"] == c]["pods_ready_mean"].mean()
            rows.append(row)
    return pd.DataFrame(rows)


def timing(sel: pd.DataFrame) -> pd.DataFrame:
    """Per load and generator: offered load, synchronisation and, for our
    open-loop generator, the lag of each request behind its schedule."""
    rows = []
    for (ld, g), x in sel.groupby(["load", "generator"]):
        row = {"load": ld, "generator": g, "runs": len(x),
               "offered_min": x["offered_pct"].min(), "offered_mean": x["offered_pct"].mean(),
               "sync_mean": x["arrival_sync_pct"].mean(),
               "sync_min": x["arrival_sync_pct"].min(), "sync_max": x["arrival_sync_pct"].max()}
        if g in ("even", "poisson"):
            lags = []
            for rid in x["run_id"]:
                f = RAW / rid / "requests.csv"
                lags.append(pd.read_csv(f, usecols=["sched_lag_ms"])["sched_lag_ms"])
            lag = pd.concat(lags)
            row.update({"lag_p99_ms": lag.quantile(0.99), "lag_max_ms": lag.max()})
        rows.append(row)
    return pd.DataFrame(rows)


def write_table(cl: pd.DataFrame) -> None:
    """Violations (%) and pod-seconds per generator, both loads."""
    gl = {"locust": "Locust", "even": "Even", "poisson": "Poisson", "k6": "k6"}
    names = {"fixed": "Fixed", "default": "Default", "responsive": "Responsive",
             "balanced": "Balanced"}
    lines = ["% Generated by analysis/generators.py -- do not edit by hand.",
             "\\begin{tabular}{llrrrrrrrr}", "\\toprule",
             " & & \\multicolumn{4}{c}{SLA violations (\\%)} & "
             "\\multicolumn{4}{c}{Pod-seconds} \\\\",
             "\\cmidrule(lr){3-6}\\cmidrule(l){7-10}",
             "Workload & Config. & " + " & ".join(gl[g] for g in GENERATORS) + " & "
             + " & ".join(gl[g] for g in GENERATORS) + " \\\\"]
    for ld in LOADS:
        lines += ["\\midrule",
                  f"\\multicolumn{{10}}{{@{{}}l}}{{\\emph{{{ld.capitalize()} load}}}} \\\\"]
        for i, w in enumerate(WORKLOADS):
            if i:
                lines.append("\\addlinespace")
            for j, c in enumerate(MAIN):
                vals = []
                for m, d in (("sla_violation_pct", 1), ("pod_seconds", 0)):
                    for g in GENERATORS:
                        r = cl[(cl["load"] == ld) & (cl["generator"] == g) & (cl["config"] == c)
                               & (cl["workload"] == w)]
                        vals.append(f"{r[m].iloc[0]:.{d}f}" if len(r) else "--")
                lines.append(" & ".join([w.capitalize() if j == 0 else "", names[c]] + vals)
                             + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    TABLES.mkdir(parents=True, exist_ok=True)
    (TABLES / "generators.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    runs = pd.read_csv(RUNS, low_memory=False)
    plan = json.loads((REPO / "experiment" / "plan_aws.json").read_text(encoding="utf-8"))
    sel = pd.concat([select(runs, ld, g) for ld, g in CELLS], ignore_index=True)
    n = sel.groupby(["load", "generator"]).size()
    print("runs per load and generator:\n" + n.to_string())
    per_cell = sel.groupby(["load", "generator", "config", "workload"]).size()
    print(f"runs per cell: {per_cell.min()}-{per_cell.max()}")

    cl = cells(sel)
    cl.to_csv(OUT / "gen_cells.csv", index=False)

    comp = []
    for (ld, g), x in sel.groupby(["load", "generator"]):
        comp.append(main_comparisons(x).assign(load=ld, generator=g))
        print(f"compared {ld}/{g}", flush=True)
    comp = pd.concat(comp, ignore_index=True)
    comp.to_csv(OUT / "gen_comparisons.csv", index=False)

    agr = pd.concat([agreement(comp, a, b, AGREE_METRICS) for a, b in AGREE_PAIRS],
                    ignore_index=True)
    agr.to_csv(OUT / "gen_agreement.csv", index=False)

    # Major 1: matched-load comparisons (Locust) against testbed A's.
    comp_a = pd.read_csv(A_COMP)
    comp_a = comp_a[comp_a["study"] == "main"]
    eq = comp[(comp["load"] == "matched") & (comp["generator"] == "locust")]
    key = ["workload", "metric", "a", "b"]
    m = comp_a[key + ["mean_a", "mean_b", "diff", "p_welch_holm"]].merge(
        eq[key + ["mean_a", "mean_b", "diff", "p_welch_holm"]], on=key, suffixes=("_A", "_B"))
    if len(m) != len(eq):
        raise SystemExit(f"A and matched-B comparisons do not match ({len(m)} of {len(eq)})")
    for t in ("A", "B"):
        m[f"outcome_{t}"] = [outcome(p, d) for p, d in zip(m[f"p_welch_holm_{t}"],
                                                         m[f"diff_{t}"])]
    m["agreement"] = [classify(a, b) for a, b in zip(m["outcome_A"], m["outcome_B"])]
    m.to_csv(OUT / "eq_vs_a.csv", index=False)

    rl = relative_load(runs, plan)
    rl.to_csv(OUT / "gen_load.csv", index=False)
    tm = timing(sel)
    tm.to_csv(OUT / "gen_timing.csv", index=False)
    write_table(cl)

    pd.set_option("display.width", 200)
    print(tm.round(2).to_string(index=False))
    print(rl.round(2).to_string(index=False))
    print("matched load vs testbed A:\n"
          + m.groupby(["metric", "agreement"]).size().unstack(fill_value=0).to_string())
    print(agr.groupby(["first", "second", "agreement"]).size().unstack(fill_value=0).to_string())
    print(cl[["load", "generator", "config", "workload", "n", "sla_violation_pct",
              "lat_p95_all_ms", "pod_seconds", "failures", "arrival_sync_pct"]]
          .round(1).to_string(index=False))


if __name__ == "__main__":
    np.seterr(all="ignore")
    main()
