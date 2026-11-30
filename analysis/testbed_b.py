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


if __name__ == "__main__":
    np.seterr(all="ignore")
    main()
