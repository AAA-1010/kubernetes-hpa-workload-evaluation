"""Equivalence tests for the article's "not worse" and "no change" statements.

Revision 4 (fourth review: a non-significant difference is not evidence of no
difference). Each statement is tested with Welch two one-sided tests (TOST,
stats_util.tost) against an equivalence margin fixed in advance (below and in
docs/revision4.md, before any revision-4 run was analysed):

  sla_violation_pct  +-2 percentage points of all requests
  lat_p95_ms         +-25 ms (10% of the 250 ms SLA)
  failure_pct        +-0.1 percentage points of all requests
  pod_seconds        +-10% of the reference configuration's mean
  goodput_rps        +-2% of the reference configuration's mean

"Not worse" statements use the one-sided non-inferiority test (p_upper: the
second configuration is not worse by the margin or more); "no change"
statements use both sides (p_tost). Every test reports the difference with its
90% confidence interval; p-values are Holm-adjusted within each statement
(family). A test that does not show equivalence is reported as inconclusive,
not as a difference.

Inputs:  results/processed/run_metrics.csv (testbed A),
         results/testbed_b/processed/run_metrics.csv (testbed B)
Outputs: results/processed/equivalence.csv, paper/tables/equivalence.tex

Usage:  python analysis/equivalence.py
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from batches import study_runs  # noqa: E402
from stats_util import holm, tost  # noqa: E402

REPO = HERE.parent
RUNS = {"A": REPO / "results" / "processed" / "run_metrics.csv",
        "B": REPO / "results" / "testbed_b" / "processed" / "run_metrics.csv"}
OUT_CSV = REPO / "results" / "processed" / "equivalence.csv"
OUT_TEX = REPO / "paper" / "tables" / "equivalence.tex"

# Margins: (kind, size). "abs": in the metric's units; "rel": share of the
# reference configuration's mean. Fixed before any revision-4 run was analysed.
MARGIN = {
    "sla_violation_pct": ("abs", 2.0),
    "lat_p95_ms": ("abs", 25.0),
    "failure_pct": ("abs", 0.1),
    "pod_seconds": ("rel", 0.10),
    "goodput_rps": ("rel", 0.02),
}
UNIT = {"sla_violation_pct": "pp", "lat_p95_ms": "ms", "failure_pct": "pp",
        "pod_seconds": "pod-s", "goodput_rps": "req/s"}
LABEL = {"sla_violation_pct": "Violations", "lat_p95_ms": "p95", "failure_pct": "Failed",
         "pod_seconds": "Pod-seconds", "goodput_rps": "Goodput"}
WORK3 = ["steady", "bursty", "periodic"]
EQ3 = [f"{w}-eq" for w in WORK3]
HPAS = ["default", "responsive", "balanced"]
MAIN = ["fixed"] + HPAS

# Statements: (id, text, kind, testbeds, [(reference, compared, workload)], metrics).
# kind "noninf": the compared configuration is not worse than the reference.
# kind "equiv": the two configurations are equivalent.
# A configuration "c@b1+b2" means configuration c in batches b1 or b2 only.
# The statements on revision-4 runs (fixed8 at the matched load, bridge, k6)
# were written before those runs were analysed.
STATEMENTS = [
    ("fixed8", "Eight fixed pods are not worse than the HPA", "noninf", ["A", "B"],
     [(h, "fixed8", w) for h in HPAS for w in WORK3 + EQ3], ["sla_violation_pct", "lat_p95_ms"]),
    ("drain", "A pre-stop delay leaves capacity and violations unchanged", "equiv", ["A", "B"],
     [("responsive", "responsive-drain", w) for w in WORK3], ["pod_seconds", "sla_violation_pct"]),
    ("ofat", "The CPU target and the scale-up rule alone do not change the outcome", "equiv",
     ["A"], [("default", c, "bursty") for c in ("ofat-target50", "ofat-target65", "ofat-up2")],
     ["sla_violation_pct", "pod_seconds", "failure_pct"]),
    ("open", "With the open-loop generator the HPA and four fixed pods do not differ", "equiv",
     ["B"], [("fixed-open", f"{h}-open", w) for h in HPAS for w in WORK3],
     ["sla_violation_pct", "lat_p95_ms", "goodput_rps"]),
    ("bridge", "The rebuilt clusters reproduce the first cluster's main experiment", "equiv",
     ["B"], [(f"{c}@aws_main", f"{c}@r4_bridge", w) for c in MAIN for w in WORK3],
     ["sla_violation_pct", "lat_p95_ms", "pod_seconds"]),
    ("k8s", "Kubernetes v1.35.11 gives the same results as v1.37.0", "equiv", ["B"],
     [(f"{c}@aws_main+r4_bridge", f"{c}@r4_k8s135", w) for c in MAIN for w in WORK3],
     ["sla_violation_pct", "lat_p95_ms", "pod_seconds"]),
    ("k6", "k6 and our open-loop generator give the same results", "equiv", ["B"],
     [(f"{c}-open-even", f"{c}-k6", w) for c in MAIN for w in EQ3],
     ["sla_violation_pct", "lat_p95_ms", "pod_seconds"]),
]


def margin(metric: str, ref_mean: float) -> float:
    kind, size = MARGIN[metric]
    return size if kind == "abs" else size * abs(ref_mean)


def select(df: pd.DataFrame, spec: str, workload: str) -> pd.DataFrame:
    config, _, batches = spec.partition("@")
    sel = df[(df["config"] == config) & (df["workload"] == workload)]
    if batches:
        sel = sel[sel["batch"].isin(batches.split("+"))]
    else:
        sel = study_runs(sel)
    return sel


def run_tests(runs: dict) -> pd.DataFrame:
    rows = []
    for sid, text, kind, beds, pairs, metrics in STATEMENTS:
        for bed in beds:
            df = runs.get(bed)
            if df is None:
                continue
            for ref, cmp_, w in pairs:
                for m in metrics:
                    x = select(df, ref, w)[m].dropna()
                    y = select(df, cmp_, w)[m].dropna()
                    if len(x) < 2 or len(y) < 2:
                        continue
                    d = margin(m, x.mean())
                    t = tost(x, y, -d, d)
                    rows.append({"statement": sid, "kind": kind, "testbed": bed, "workload": w,
                                 "metric": m, "reference": ref, "compared": cmp_,
                                 "n_ref": len(x), "n_cmp": len(y), "mean_ref": x.mean(),
                                 "mean_cmp": y.mean(), "margin": d, **t,
                                 "p": t["p_upper"] if kind == "noninf" else t["p_tost"]})
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    out["p_holm"] = np.nan
    for _, idx in out.groupby(["statement", "testbed"]).groups.items():
        out.loc[idx, "p_holm"] = holm(out.loc[idx, "p"].to_numpy())
    out["shown"] = out["p_holm"] < 0.05
    return out


STATEMENT = {"fixed8": "Fixed-8 not worse than HPA", "drain": "Pre-stop delay: no change",
             "ofat": "One-factor variants: no change", "open": "Open loop: HPA = 4 fixed pods",
             "bridge": "Rebuilt clusters: no change", "k8s": "Kubernetes version: no change",
             "k6": "k6 vs.\\ even arrivals: no change"}


def write_table(res: pd.DataFrame) -> None:
    lines = [
        "% Generated by analysis/equivalence.py -- do not edit by hand.",
        "\\begin{tabular}{llllrrr}",
        "\\toprule",
        "Statement & Bed & Metric & Margin & Tests & Shown & Max.\\ bound/margin \\\\",
        "\\midrule",
    ]
    res = res.copy()
    matched = res["workload"].str.endswith("-eq") & (res["statement"] != "k6")
    res["group"] = res["statement"].map(STATEMENT) + np.where(matched, ", matched load", "")
    for (grp, bed, m), g in res.groupby(["group", "testbed", "metric"], sort=False):
        kind, size = MARGIN[m]
        mtxt = f"$\\pm${size:g} {UNIT[m]}" if kind == "abs" else f"$\\pm${size * 100:g}\\%"
        worst = g.apply(lambda r: max(abs(r["ci90_lo"]), abs(r["ci90_hi"])) / r["margin"]
                        if g["kind"].iloc[0] == "equiv" else r["ci90_hi"] / r["margin"], axis=1)
        bound = f"{round(worst.max(), 2) + 0.0:.2f}".replace("-", "$-$")
        lines.append(f"{grp} & {bed} & {LABEL[m]} & {mtxt} & {len(g)} & {int(g['shown'].sum())} & "
                     f"{bound} \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    OUT_TEX.parent.mkdir(parents=True, exist_ok=True)
    OUT_TEX.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    runs = {bed: pd.read_csv(p) for bed, p in RUNS.items() if p.exists()}
    res = run_tests(runs)
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    res.to_csv(OUT_CSV, index=False)
    write_table(res)
    for (sid, bed), g in res.groupby(["statement", "testbed"], sort=False):
        print(f"{sid:7s} {bed}: {int(g['shown'].sum())} of {len(g)} tests show "
              f"{'non-inferiority' if g['kind'].iloc[0] == 'noninf' else 'equivalence'}")
    print(f"wrote {OUT_CSV.relative_to(REPO)} and {OUT_TEX.relative_to(REPO)}")


if __name__ == "__main__":
    main()
