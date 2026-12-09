"""TeaStore, a second application on testbed B (revision 4, reviewer comment
major 5; design in docs/revision4.md).

Runs: batches r4_ts and r4_ts2, the four main configurations scaling the
TeaStore WebUI (<config>-ts) under the three main workloads (<workload>-ts),
Locust, runs 1-10. Calibrations (fixed1-ts) and pilots (runs 91-92) are not
used.

The analysis is the main experiment's, unchanged (stats.main_comparisons):
for each workload and metric the six pairs of configurations, difference in
means with a Welch 95% CI, Welch's t-test, a permutation test and Hedges' g,
Holm within each family of six. Each comparison is then set against the same
comparison for the CPU-bound application on testbed B and classified as in
testbed_b.py (same, opposite, only one application, neither):
  * cpu-original: aws_main, runs 1-10 (44% of testbed A's relative load);
  * cpu-matched:  r4_eq, runs 1-10 (testbed A's relative load), only when all
    ten runs of every cell are present.
TeaStore ran at 82% of testbed A's relative load (docs/revision4.md).

Start-up of new WebUI pods: each failed request is placed by when it ended
(start + latency). It counts as "during start-up" if it ended within
STARTUP_S seconds after a WebUI pod that was not there at the start became
ready in the Service (EndpointSlice). STARTUP_S = 90 s comes from the second
pilot, written before the main batches ("requests to them timed out until
they warmed up, t = 50-90 s"). As a chance baseline the script reports the
share of the run covered by these windows.

Halves (descriptive, added after the first look at the results): per run,
SLA violations and failed requests in the first and second five minutes, and
the WebUI's and back-end services' CPU time per successful page action
(mean CPU from cluster.csv divided by successful actions per second), to see
whether the configurations differ once the pods the HPA added have warmed up.

Inputs:  HPA_RUNS     run metrics of the TeaStore runs (default
                      results/testbed_b/processed/run_metrics.csv)
         HPA_CPU_RUNS run metrics of the CPU-bound runs on testbed B (default
                      the same file)
         HPA_RAW      raw runs (default results/testbed_b/raw), for start-up
Outputs: <HPA_OUT>/teastore_cells.csv, teastore_pairs.csv,
         teastore_vs_cpu.csv, teastore_startup.csv, teastore_halves.csv (HPA_OUT default
         results/testbed_b/processed); paper/tables/teastore.tex

Usage:  python analysis/teastore.py
"""

import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stats import MAIN, WORKLOADS, family, main_comparisons  # noqa: E402,F401
from stats_util import mean_ci95  # noqa: E402
from analyze import duration_s  # noqa: E402

REPO = HERE.parent
OUT = REPO / os.environ.get("HPA_OUT", "results/testbed_b/processed")
RUNS = Path(os.environ["HPA_RUNS"]) if "HPA_RUNS" in os.environ else OUT / "run_metrics.csv"
CPU_RUNS = Path(os.environ["HPA_CPU_RUNS"]) if "HPA_CPU_RUNS" in os.environ else RUNS
RAW = Path(os.environ["HPA_RAW"]) if "HPA_RAW" in os.environ else REPO / "results/testbed_b/raw"
TABLES = REPO / "paper" / "tables"
ALPHA = 0.05
STARTUP_S = 90.0
NAME = {"fixed": "Fixed", "default": "Default", "responsive": "Responsive", "balanced": "Balanced"}
CELL_METRICS = ["sla_violation_pct", "lat_p95_ms", "lat_p95_all_ms", "failure_pct", "failures",
                "pod_seconds", "pods_ready_max", "offered_pct", "throughput_rps",
                "arrival_sync_pct", "cpu_util_pct_mean"]


def teastore_runs() -> pd.DataFrame:
    r = pd.read_csv(RUNS)
    r = r[r["batch"].isin(["r4_ts", "r4_ts2"]) & r["rep"].between(1, 10)].copy()
    r = r[r["config"].isin([f"{c}-ts" for c in MAIN])
          & r["workload"].isin([f"{w}-ts" for w in WORKLOADS])]
    assert (r["generator"] == "locust").all(), "TeaStore runs use Locust only"
    r["config"] = r["config"].str.replace("-ts", "", regex=False)
    r["workload"] = r["workload"].str.replace("-ts", "", regex=False)
    n = r.groupby(["config", "workload"]).size()
    assert len(n) == 12 and (n == 10).all(), f"expected 10 runs per cell:\n{n}"
    return r


def cpu_runs(batch: str, suffix: str) -> pd.DataFrame | None:
    r = pd.read_csv(CPU_RUNS)
    r = r[(r["batch"] == batch) & r["config"].isin(MAIN) & (r["generator"] == "locust")
          & r["workload"].isin([w + suffix for w in WORKLOADS]) & r["rep"].between(1, 10)].copy()
    r["workload"] = r["workload"].str.replace(suffix, "", regex=False) if suffix else r["workload"]
    n = r.groupby(["config", "workload"]).size()
    if len(n) != 12 or not (n == 10).all():
        return None
    return r


def outcome(p_holm: float, diff: float) -> str:
    if pd.isna(p_holm) or p_holm >= ALPHA:
        return "no difference"
    return "b lower" if diff < 0 else "a lower"


def classify(ot: str, oc: str) -> str:
    st, sc = ot != "no difference", oc != "no difference"
    if st and sc:
        return "same" if ot == oc else "opposite"
    return "only TeaStore" if st else ("only CPU-bound" if sc else "neither")


def cells(r: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for w in WORKLOADS:
        for c in MAIN:
            x = r[(r["config"] == c) & (r["workload"] == w)]
            row = {"workload": w, "config": c, "n": len(x)}
            for m in CELL_METRICS:
                mean, lo, hi = mean_ci95(x[m].dropna())
                row.update({m: mean, f"{m}_lo": lo, f"{m}_hi": hi, f"{m}_sd": x[m].std(ddof=1)})
            row["sla_violation_pct_rank"] = np.nan
            rows.append(row)
    df = pd.DataFrame(rows)
    df["sla_violation_pct_rank"] = df.groupby("workload")["sla_violation_pct"].rank()
    return df


def read_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def union_length(spans: list[tuple[float, float]], start: float, end: float) -> float:
    spans = sorted((max(a, start), min(b, end)) for a, b in spans if b > start and a < end)
    total, ca, cb = 0.0, None, None
    for a, b in spans:
        if cb is None or a > cb:
            if cb is not None:
                total += cb - ca
            ca, cb = a, b
        else:
            cb = max(cb, b)
    return total + (cb - ca if cb is not None else 0.0)


def startup(run_ids: list[str], plan: dict) -> pd.DataFrame:
    rows = []
    for rid in run_ids:
        d = RAW / rid
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        dur = duration_s(meta["workload"], plan)
        skew = meta.get("docker_minus_host_s", 0.0)
        start = float((d / "requests.csv.start").read_text().strip()) - skew
        end = start + dur
        # Pods that existed before the measured run started (seen in any
        # EndpointSlice snapshot before it, ready or not; a pod that only
        # failed its readiness check for a while is not new). Every other pod
        # is new, and its start-up window opens when it is first ready.
        events = read_jsonl(d / "endpoints_watch.jsonl")
        before = [e for e in events if e["host_ts"] < start] or events[:1]
        initial = {x["pod"] for e in before for x in e.get("endpoints", []) if x.get("pod")}
        slices: dict[str, dict] = {}
        ready_at: dict[str, float] = {}
        for ev in events:
            slices[ev["name"]] = {e["pod"]: e for e in ev.get("endpoints", []) if e.get("pod")}
            if ev["host_ts"] < start:
                continue
            for s_ in slices.values():
                for p, e in s_.items():
                    if e.get("ready") and p not in initial and p not in ready_at:
                        ready_at[p] = ev["host_ts"]
        spans = [(t, t + STARTUP_S) for t in ready_at.values()]
        req = pd.read_csv(d / "requests.csv")
        failed = req[req["success"] == 0]
        ft = (failed["start_ts"] + failed["latency_ms"] / 1000.0).to_numpy() - skew
        ft = ft[(ft >= start) & (ft <= end)]
        inside = np.zeros(len(ft), dtype=bool)
        for a, b in spans:
            inside |= (ft >= a) & (ft <= b)
        rows.append({"run_id": rid, "config": meta["config"].replace("-ts", ""),
                     "workload": meta["workload"].replace("-ts", ""), "rep": meta["rep"],
                     "new_pods_ready": len(ready_at), "failures": len(ft),
                     "failures_in_startup": int(inside.sum()),
                     "startup_coverage_pct": 100.0 * union_length(spans, start, end) / dur})
    return pd.DataFrame(rows)


def halves(run_ids: list[str], plan: dict) -> pd.DataFrame:
    rows = []
    for rid in run_ids:
        d = RAW / rid
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        dur = duration_s(meta["workload"], plan)
        sla = plan["configs"][meta["config"]]["sla_ms"]
        skew = meta.get("docker_minus_host_s", 0.0)
        start = float((d / "requests.csv.start").read_text().strip()) - skew
        req = pd.read_csv(d / "requests.csv")
        t = req["start_ts"] - skew - start
        viol = (req["success"] == 0) | (req["latency_ms"] > sla)
        cl = pd.read_csv(d / "cluster.csv")
        ct = cl["ts"] - start
        for half, (a, b) in (("first", (0, dur / 2)), ("second", (dur / 2, dur))):
            sel = (t >= a) & (t < b)
            ok_rate = int((sel & (req["success"] == 1)).sum()) / (b - a)
            cc = cl[(ct >= a) & (ct < b)]
            rows.append({"run_id": rid, "config": meta["config"].replace("-ts", ""),
                         "workload": meta["workload"].replace("-ts", ""), "rep": meta["rep"],
                         "half": half, "requests": int(sel.sum()),
                         "sla_violation_pct": 100.0 * viol[sel].mean(),
                         "failure_pct": 100.0 * (req.loc[sel, "success"] == 0).mean(),
                         "pods_ready_mean": cc["pods_ready"].mean(),
                         "web_cpu_ms_per_action": cc["cpu_m_total"].mean() / ok_rate,
                         "other_cpu_ms_per_action": cc["cpu_m_other"].mean() / ok_rate})
    return pd.DataFrame(rows)


def fmt(x: float, d: int) -> str:
    return "--" if pd.isna(x) else f"{x:.{d}f}"  # no thousands separator, as in the other tables


def write_table(c: pd.DataFrame) -> None:
    cols = [("sla_violation_pct", 1), ("lat_p95_all_ms", 0), ("failure_pct", 2),
            ("pod_seconds", 0), ("offered_pct", 0), ("arrival_sync_pct", 0)]
    # Narrow enough for one column: units in the caption, workloads as row
    # headings rather than a column of their own.
    lines = ["\\begin{tabular}{lrrrrrr}", "\\toprule",
             "Configuration & Viol. & p95$^{*}$ & Failed & Pod-s & Sent & Sync. \\\\"]
    for w in WORKLOADS:
        lines.append("\\midrule")
        lines.append(f"\\multicolumn{{7}}{{l}}{{\\emph{{{w.capitalize()}}}}} \\\\")
        sub = c[c["workload"] == w]
        best = sub["sla_violation_pct"].min()
        for cfg in MAIN:
            row = sub[sub["config"] == cfg].iloc[0]
            vals = []
            for m, dg in cols:
                s = fmt(row[m], dg)
                if m == "sla_violation_pct" and row[m] == best:
                    s = f"\\textbf{{{s}}}"
                vals.append(s)
            lines.append(f"{NAME[cfg]} & " + " & ".join(vals) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    (TABLES / "teastore.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    ts = teastore_runs()
    plan = json.loads((REPO / "experiment" / "plan_aws.json").read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    c = cells(ts)
    c.to_csv(OUT / "teastore_cells.csv", index=False)
    pairs = main_comparisons(ts)
    pairs.to_csv(OUT / "teastore_pairs.csv", index=False)

    rows = []
    for label, batch, suffix in [("cpu-original", "aws_main", ""), ("cpu-matched", "r4_eq", "-eq")]:
        cpu = cpu_runs(batch, suffix)
        if cpu is None:
            print(f"{label}: not all runs present, skipped")
            continue
        cp = main_comparisons(cpu)
        m = pairs.merge(cp, on=["workload", "metric", "a", "b"], suffixes=("_ts", "_cpu"))
        for _, x in m.iterrows():
            ot = outcome(x["p_welch_holm_ts"], x["diff_ts"])
            oc = outcome(x["p_welch_holm_cpu"], x["diff_cpu"])
            rows.append({"reference": label, "workload": x["workload"], "metric": x["metric"],
                         "a": x["a"], "b": x["b"], "diff_ts": x["diff_ts"],
                         "p_holm_ts": x["p_welch_holm_ts"], "diff_cpu": x["diff_cpu"],
                         "p_holm_cpu": x["p_welch_holm_cpu"], "teastore": ot, "cpu": oc,
                         "class": classify(ot, oc)})
    vs = pd.DataFrame(rows)
    vs.to_csv(OUT / "teastore_vs_cpu.csv", index=False)

    st = startup(ts["run_id"].tolist(), plan)
    st.to_csv(OUT / "teastore_startup.csv", index=False)
    hv = halves(ts["run_id"].tolist(), plan)
    hv.to_csv(OUT / "teastore_halves.csv", index=False)
    write_table(c)

    pd.set_option("display.width", 200)
    print(c[["workload", "config", "sla_violation_pct", "lat_p95_all_ms", "failure_pct",
             "pod_seconds", "offered_pct", "arrival_sync_pct"]].round(2).to_string(index=False))
    sig = pairs[pairs["p_welch_holm"] < ALPHA]
    print(f"\n{len(sig)} of {len(pairs)} TeaStore comparisons significant (Holm within family)")
    if not vs.empty:
        print(vs.groupby(["reference", "class"]).size().to_string())
    g = st.groupby("config")[["failures", "failures_in_startup", "new_pods_ready"]].sum()
    g["share_pct"] = 100 * g["failures_in_startup"] / g["failures"]
    g["coverage_pct"] = st.groupby("config")["startup_coverage_pct"].mean()
    print("\nfailures during start-up of new WebUI pods:\n" + g.round(1).to_string())


if __name__ == "__main__":
    main()
