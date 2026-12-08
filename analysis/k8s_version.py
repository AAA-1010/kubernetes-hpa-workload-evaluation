"""Revision 4, major comment 5: the main experiment on a second Kubernetes version.

Batch r4_k8s135 repeats testbed B's main experiment (four configurations x
three workloads, ten runs each, Locust, original load) on cluster b5 with
Kubernetes v1.35.11; every other cluster ran v1.37.0. Two questions:

1. Does any configuration's result change with the version? Each cell
   (configuration x workload) of v1.35.11 is compared with the same cell on
   v1.37.0: the first cluster's main experiment plus the bridge runs on the
   rebuilt clusters (aws_main + r4_bridge, the reference fixed in
   analysis/equivalence.py before the runs). Welch test, exact permutation
   test and Hedges' g; Holm within each workload x metric (four tests).
   The equivalence test of the same statement is in equivalence.py.
2. Do the conclusions change? The pairwise comparisons of the main experiment
   (stats.main_comparisons: six pairs per workload and metric, Holm within
   each family) are run on v1.35.11 and classified against those of
   aws_main (v1.37.0): same significant direction, opposite, significant in
   one version only, or in neither.
3. The equivalence statement "k8s" of equivalence.py (margins fixed before
   the runs), on the same runs.

Inputs:  results/testbed_b/processed/run_metrics.csv (or HPA_RUNS)
Outputs: results/testbed_b/processed/k8s_{cells,direct,vs_main,equiv}.csv

Usage:  python analysis/k8s_version.py
"""

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stats import MAIN, METRICS, WORKLOADS, compare, family, main_comparisons  # noqa: E402
from stats_util import mean_ci95  # noqa: E402
import equivalence as eq  # noqa: E402

REPO = HERE.parent
OUT = REPO / os.environ.get("HPA_OUT", "results/testbed_b/processed")
RUNS = Path(os.environ["HPA_RUNS"]) if "HPA_RUNS" in os.environ else OUT / "run_metrics.csv"
ALPHA = 0.05
CELL_METRICS = ["sla_violation_pct", "lat_p95_ms", "failure_pct", "pod_seconds", "goodput_rps",
                "pods_ready_max", "scale_up_actions", "offered_pct"]


def select(r: pd.DataFrame, batches: list[str], reps: range) -> pd.DataFrame:
    x = r[r["batch"].isin(batches) & r["config"].isin(MAIN) & r["workload"].isin(WORKLOADS)
          & (r["generator"] == "locust") & r["rep"].between(reps.start, reps.stop - 1)].copy()
    return x


def outcome(p_holm: float, diff: float) -> str:
    if pd.isna(p_holm) or p_holm >= ALPHA:
        return "no difference"
    return "b lower" if diff < 0 else "a lower"


def classify(o135: str, o137: str) -> str:
    s1, s2 = o135 != "no difference", o137 != "no difference"
    if s1 and s2:
        return "same" if o135 == o137 else "opposite"
    return "only v1.35" if s1 else ("only v1.37" if s2 else "neither")


def cells(r: pd.DataFrame, version: str) -> list[dict]:
    rows = []
    for w in WORKLOADS:
        for c in MAIN:
            x = r[(r["config"] == c) & (r["workload"] == w)]
            row = {"version": version, "workload": w, "config": c, "n": len(x)}
            for m in CELL_METRICS:
                mean, lo, hi = mean_ci95(x[m].dropna())
                row.update({m: mean, f"{m}_lo": lo, f"{m}_hi": hi})
            rows.append(row)
    return rows


def main() -> None:
    r = pd.read_csv(RUNS)
    v135 = select(r, ["r4_k8s135"], range(101, 111))
    main137 = select(r, ["aws_main"], range(1, 11))
    ref137 = select(r, ["aws_main", "r4_bridge"], range(1, 14))
    n = v135.groupby(["config", "workload"]).size()
    assert len(n) == 12 and (n == 10).all(), f"expected 10 v1.35 runs per cell:\n{n}"
    n = main137.groupby(["config", "workload"]).size()
    assert len(n) == 12 and (n == 10).all(), f"expected 10 aws_main runs per cell:\n{n}"
    assert set(v135["cluster"]) == {"b5"}, "v1.35.11 runs must come from cluster b5"
    n_bridge = ref137[ref137["batch"] == "r4_bridge"].groupby(["config", "workload"]).size()

    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(cells(v135, "1.35.11") + cells(ref137, "1.37.0")).to_csv(
        OUT / "k8s_cells.csv", index=False)

    # 1. The same cell on both versions (a = v1.37.0, b = v1.35.11).
    both = pd.concat([ref137.assign(config=ref137["config"] + "@137"),
                      v135.assign(config=v135["config"] + "@135")])
    rows = []
    for w in WORKLOADS:
        for m in METRICS:
            rows += family([compare(both, f"{c}@137", f"{c}@135", w, m) for c in MAIN])
    direct = pd.DataFrame(rows)
    direct["config"] = direct["a"].str.replace("@137", "", regex=False)
    direct.to_csv(OUT / "k8s_direct.csv", index=False)

    # 2. The conclusions: pairwise comparisons on each version.
    p135 = main_comparisons(v135)
    p137 = main_comparisons(main137)
    mm = p135.merge(p137, on=["workload", "metric", "a", "b"], suffixes=("_135", "_137"))
    vs = []
    for _, x in mm.iterrows():
        o1 = outcome(x["p_welch_holm_135"], x["diff_135"])
        o2 = outcome(x["p_welch_holm_137"], x["diff_137"])
        vs.append({"workload": x["workload"], "metric": x["metric"], "a": x["a"], "b": x["b"],
                   "diff_135": x["diff_135"], "p_holm_135": x["p_welch_holm_135"],
                   "diff_137": x["diff_137"], "p_holm_137": x["p_welch_holm_137"],
                   "v135": o1, "v137": o2, "class": classify(o1, o2)})
    vs = pd.DataFrame(vs)
    vs.to_csv(OUT / "k8s_vs_main.csv", index=False)

    # 3. The equivalence statement fixed before the runs (equivalence.py, "k8s").
    eq.STATEMENTS = [s for s in eq.STATEMENTS if s[0] == "k8s"]
    equiv = eq.run_tests({"B": r[r["generator"] == "locust"]})
    equiv.to_csv(OUT / "k8s_equiv.csv", index=False)

    pd.set_option("display.width", 220)
    print(f"bridge runs in the v1.37 reference per cell: {sorted(set(n_bridge))}")
    show = direct[direct["metric"].isin(["sla_violation_pct", "lat_p95_ms", "failure_pct",
                                         "pod_seconds"])]
    print(show[["workload", "metric", "config", "mean_a", "mean_b", "diff", "ci_lo", "ci_hi",
                "g", "p_welch_holm", "p_perm_holm"]].round(3).to_string(index=False))
    sig = direct[direct["p_welch_holm"] < ALPHA]
    print(f"\n{len(sig)} of {len(direct)} same-cell comparisons differ between versions (Holm)")
    print(vs.groupby("class").size().to_string())
    print(vs[vs["metric"] == "sla_violation_pct"].groupby("class").size().to_string())
    for m, g in equiv.groupby("metric", sort=False):
        print(f"equivalence {m}: shown in {int(g['shown'].sum())} of {len(g)}")


if __name__ == "__main__":
    main()
