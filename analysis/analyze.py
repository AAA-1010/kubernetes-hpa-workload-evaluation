"""Turn raw run data into per-run metrics, summary tables and time series.

Inputs:  results/raw/<config>__<workload>__r<rep>/  (requests.csv, cluster.csv, meta.json)
Outputs: results/processed/run_metrics.csv     one row per run
         results/processed/summary.csv         mean and std per configuration x workload
         results/processed/timeseries.csv      10 s bins per run (for figures)
         paper/tables/*.tex                    LaTeX tables used in the article

Usage:  python analysis/analyze.py
        Testbed B (revision 2): HPA_PLAN=experiment/plan_aws.json
        HPA_RAW=results/testbed_b/raw HPA_OUT=results/testbed_b/processed
        python analysis/analyze.py   (the LaTeX tables are then not rewritten)
"""

import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
RAW = REPO / os.environ.get("HPA_RAW", "results/raw")
OUT = REPO / os.environ.get("HPA_OUT", "results/processed")
PLAN = REPO / os.environ.get("HPA_PLAN", "experiment/plan.json")
TESTBED_A = "HPA_RAW" not in os.environ
TABLES = REPO / "paper" / "tables"
sys.path.insert(0, str(REPO / "workloads"))
from shapes import duration_s, users_at  # noqa: E402

CONFIG_ORDER = ["fixed", "default", "responsive", "balanced"]
WORKLOAD_ORDER = ["steady", "bursty", "periodic"]
BIN_S = 10
# Alternative SLA thresholds for the sensitivity analysis (revision 1).
SLA_ALTERNATIVES_MS = [150, 200, 300, 400, 500]
# Failed requests are counted at the client timeout in the failure-inclusive
# latency percentiles: a user who gets an error is at least as badly served
# as one who waited the full timeout (workloads/locustfile.py, openloop.py).
TIMEOUT_MS = 10_000.0
# Node-level cost model (revision 2): a c7i-flex.large node (2 vCPU) has about
# 1.9 vCPU allocatable; after the per-node system pods (kube-proxy, Flannel)
# seven web pods with a 250m CPU request fit on one node.
PODS_PER_NODE = 7
CA_UNNEEDED_S = 600


def load_plan() -> dict:
    return json.loads(PLAN.read_text(encoding="utf-8"))


def load_run(run_dir: Path, plan: dict):
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    t0_docker = float((run_dir / "requests.csv.start").read_text().strip())
    t0_host = t0_docker - meta["docker_minus_host_s"]
    req = pd.read_csv(run_dir / "requests.csv")
    req["t"] = req["start_ts"] - t0_docker
    req = req[(req["t"] >= 0) & (req["t"] < duration_s(meta["workload"], plan))].copy()
    cl = pd.read_csv(run_dir / "cluster.csv")
    cl["t"] = cl["ts"] - t0_host
    return meta, req, cl


def step_integral(t: np.ndarray, y: np.ndarray, start: float, end: float) -> float:
    """Integral of a sample-and-hold signal over [start, end]."""
    if len(t) == 0:
        return float("nan")
    total = 0.0
    for i in range(len(t)):
        a = max(t[i], start)
        b = min(t[i + 1] if i + 1 < len(t) else end, end)
        if b > a:
            total += y[i] * (b - a)
    # before the first sample, hold the first value
    if t[0] > start:
        total += y[0] * (min(t[0], end) - start)
    return total


def first_increase_delay(cl: pd.DataFrame, column: str, onset: float, until: float) -> float:
    before = cl[cl["t"] <= onset]
    if before.empty:
        return float("nan")
    level = before[column].iloc[-1]
    after = cl[(cl["t"] > onset) & (cl["t"] < until)]
    up = after[after[column] > level]
    return float(up["t"].iloc[0] - onset) if not up.empty else float("nan")


def run_metrics(meta: dict, req: pd.DataFrame, cl: pd.DataFrame, plan: dict) -> dict:
    dur = duration_s(meta["workload"], plan)
    # Revision 4: a configuration may set its own SLA (TeaStore, calibrated
    # separately, docs/revision4.md); otherwise the plan's.
    sla = plan["configs"].get(meta["config"], {}).get("sla_ms", plan["sla_ms"])
    ok = req[req["success"] == 1]
    total = len(req)
    m = {k: meta[k] for k in ("run_id", "config", "workload", "rep", "order")}
    m["batch"] = meta.get("batch", "main")
    m["generator"] = meta.get("generator", "locust")
    m["cluster"] = meta.get("cluster", "default")  # revision 4: testbed-B cluster
    m["requests"] = total
    m["failures"] = total - len(ok)
    m["failure_pct"] = 100.0 * m["failures"] / total if total else float("nan")
    m["throughput_rps"] = len(ok) / dur
    m["lat_mean_ms"] = ok["latency_ms"].mean()
    m["lat_p50_ms"] = ok["latency_ms"].quantile(0.50)
    m["lat_p95_ms"] = ok["latency_ms"].quantile(0.95)
    m["lat_p99_ms"] = ok["latency_ms"].quantile(0.99)
    violations = (req["success"] == 0) | (req["latency_ms"] > sla)
    m["sla_violation_pct"] = 100.0 * violations.sum() / total if total else float("nan")
    for thr in SLA_ALTERNATIVES_MS:
        v = (req["success"] == 0) | (req["latency_ms"] > thr)
        m[f"sla_viol_{thr}_pct"] = 100.0 * v.sum() / total if total else float("nan")
    # Failure-inclusive ("user-perceived") latency: a failure counts as the 10 s
    # timeout, or as its own duration when it took longer than that.
    lat_all = req["latency_ms"].where(req["success"] == 1, req["latency_ms"].clip(lower=TIMEOUT_MS))
    m["lat_p95_all_ms"] = lat_all.quantile(0.95)
    m["lat_p99_all_ms"] = lat_all.quantile(0.99)
    # Goodput: requests per second that succeeded within the SLA.
    m["goodput_rps"] = (~violations).sum() / dur
    # Offered load compared with the schedule (the closed-loop generator sends
    # less than scheduled when responses are slow).
    target = np.array([users_at(meta["workload"], t, plan) for t in range(dur)], dtype=float)
    m["target_requests"] = float(target.sum())
    m["offered_pct"] = 100.0 * total / target.sum()
    spec_w = plan["workloads"][meta["workload"]]
    if "bursts_s" in spec_w:
        in_burst = np.zeros(len(req), dtype=bool)
        target_burst = 0.0
        for a, b in spec_w["bursts_s"]:
            in_burst |= ((req["t"] >= a) & (req["t"] < b)).to_numpy()
            target_burst += target[a:b].sum()
        m["burst_offered_pct"] = 100.0 * in_burst.sum() / target_burst
        bv = violations.to_numpy()[in_burst]
        m["burst_sla_violation_pct"] = 100.0 * bv.mean() if len(bv) else float("nan")
    else:
        m["burst_offered_pct"] = m["burst_sla_violation_pct"] = float("nan")

    # Arrival synchronisation: in each second with at least 10 requests, the share
    # of that second's requests that started within its busiest 100 ms. Evenly
    # spaced arrivals give 10%; users that all fire together give close to 100%.
    sec = np.floor(req["t"].to_numpy()).astype(int)
    phase = np.floor((req["t"].to_numpy() % 1.0) * 10).astype(int)
    counts = pd.crosstab(sec, phase)
    counts = counts[counts.sum(axis=1) >= 10]

    def sync(a: float, b: float) -> float:
        c = counts[(counts.index >= a) & (counts.index < b)]
        return 100.0 * (c.max(axis=1) / c.sum(axis=1)).mean() if len(c) else float("nan")

    m["arrival_sync_pct"] = sync(0, dur)
    # The same for the quiet phase before the first burst (20 req/s, t = 40-110 s)
    # and for each burst, with the median latency there.
    nan = float("nan")
    m["arrival_sync_low_pct"] = m["lat_p50_low_ms"] = nan
    m["arrival_sync_burst1_pct"] = m["arrival_sync_burst2_pct"] = nan
    # Revision 4: also for workloads with the bursty schedule at another load
    # (bursty-eq, TeaStore); not for bursty-60, whose bursts differ.
    if spec_w.get("bursts_s") == plan["workloads"]["bursty"]["bursts_s"]:
        low = (req["t"] >= 40) & (req["t"] < 110)
        m["arrival_sync_low_pct"] = sync(40, 110)
        m["lat_p50_low_ms"] = req.loc[low & (req["success"] == 1), "latency_ms"].median()
        for i, (a, b) in enumerate(plan["workloads"]["bursty"]["bursts_s"], start=1):
            m[f"arrival_sync_burst{i}_pct"] = sync(a, b)

    in_run = cl[(cl["t"] >= 0) & (cl["t"] <= dur)]
    t = cl["t"].to_numpy()
    m["pods_ready_mean"] = in_run["pods_ready"].mean()
    m["pods_ready_max"] = in_run["pods_ready"].max()
    m["pod_seconds"] = step_integral(t, cl["pods_allocated"].to_numpy(dtype=float), 0, dur)
    # Revision 2: node-level capacity. Pods are packed onto 2-vCPU nodes
    # (PODS_PER_NODE web pods each, by CPU request); node_seconds adds and
    # removes nodes the moment they are needed, node_seconds_ca keeps a node
    # until it has been unneeded for CA_UNNEEDED_S, as the Kubernetes Cluster
    # Autoscaler does by default (scale-down-unneeded-time 10 min).
    pods = cl["pods_allocated"].to_numpy(dtype=float)
    need = np.maximum(1, np.ceil(pods / PODS_PER_NODE))
    m["node_seconds"] = step_integral(t, need, 0, dur)
    held = np.array([need[(t >= ti - CA_UNNEEDED_S) & (t <= ti)].max() for ti in t])
    m["node_seconds_ca"] = step_integral(t, held, 0, dur)

    spec = cl[(cl["t"] >= 0) & (cl["t"] <= dur)]["spec_replicas"].to_numpy()
    diffs = np.diff(spec) if len(spec) > 1 else np.array([])
    m["scale_up_actions"] = int((diffs > 0).sum())
    m["scale_down_actions"] = int((diffs < 0).sum())
    m["scaling_actions"] = m["scale_up_actions"] + m["scale_down_actions"]

    # Warm-up workloads (TeaStore, revision 4) have no onsets: one load phase from t = 0.
    onsets = plan["workloads"][meta["workload"]].get("onsets_s", [0])
    bounds = onsets[1:] + [dur]
    scales = meta.get("hpa_manifest") or meta["config"].startswith("predictive")
    if not scales:  # fixed replica counts: nothing scales
        m["scale_up_delay_s"] = m["ready_delay_s"] = float("nan")
    else:
        d_spec = [first_increase_delay(cl, "spec_replicas", o, b) for o, b in zip(onsets, bounds)]
        d_ready = [first_increase_delay(cl, "pods_ready", o, b) for o, b in zip(onsets, bounds)]
        m["scale_up_delay_s"] = np.nanmean(d_spec) if not np.all(np.isnan(d_spec)) else float("nan")
        m["ready_delay_s"] = np.nanmean(d_ready) if not np.all(np.isnan(d_ready)) else float("nan")

    cpu = pd.to_numeric(in_run["cpu_m_total"], errors="coerce")
    pods = pd.to_numeric(in_run["metrics_pods"], errors="coerce")
    mem = pd.to_numeric(in_run["mem_mib_total"], errors="coerce")
    request_m = 250.0  # CPU request per pod (k8s/base/app.yaml)
    m["cpu_util_pct_mean"] = (100.0 * cpu / (pods * request_m)).mean()
    m["cpu_cores_mean"] = (cpu / 1000.0).mean()
    m["mem_mib_per_pod_mean"] = (mem / pods).mean()
    # Successful requests per pod-second: a simple efficiency measure.
    m["req_per_pod_second"] = len(ok) / m["pod_seconds"] if m["pod_seconds"] else float("nan")
    return m


def timeseries(meta: dict, req: pd.DataFrame, cl: pd.DataFrame, plan: dict) -> pd.DataFrame:
    dur = duration_s(meta["workload"], plan)
    sla = plan["configs"].get(meta["config"], {}).get("sla_ms", plan["sla_ms"])
    edges = np.arange(0, dur + BIN_S, BIN_S)
    req = req.assign(bin=pd.cut(req["t"], edges, right=False, labels=edges[:-1]))
    grouped = req.groupby("bin", observed=False)
    ts = pd.DataFrame({
        "t": edges[:-1],
        "rps": grouped["success"].sum().to_numpy() / BIN_S,
        "p95_ms": grouped["latency_ms"].quantile(0.95).to_numpy(),
        "sla_violation_pct": grouped.apply(
            lambda g: 100.0 * (((g["success"] == 0) | (g["latency_ms"] > sla)).mean())
            if len(g) else np.nan, include_groups=False).to_numpy(),
    })
    ts["target_users"] = [users_at(meta["workload"], t, plan) for t in ts["t"]]
    # cluster state: last sample at or before the end of each bin
    cl_sorted = cl.sort_values("t")
    idx = np.searchsorted(cl_sorted["t"].to_numpy(), ts["t"].to_numpy() + BIN_S, side="right") - 1
    idx = np.clip(idx, 0, len(cl_sorted) - 1)
    for col in ("spec_replicas", "pods_ready", "pods_allocated"):
        ts[col] = cl_sorted[col].to_numpy()[idx]
    for k in ("run_id", "config", "workload", "rep"):
        ts[k] = meta[k]
    return ts


def lowest(values: list, digits: int) -> set:
    """Indices of the lowest value at the printed precision (ties included);
    the tables print these in bold."""
    r = [round(float(v), digits) if pd.notna(v) else None for v in values]
    ok = [v for v in r if v is not None]
    if not ok:
        return set()
    m = min(ok)
    return {i for i, v in enumerate(r) if v == m}


def fmt(mean: float, std: float, digits: int = 1, bold: bool = False) -> str:
    if pd.isna(mean):
        return "--"
    m = f"{mean:.{digits}f}"
    if bold:
        m = f"\\textbf{{{m}}}"
    return f"{m} $\\pm$ {std:.{digits}f}"


def write_tables(summary: pd.DataFrame) -> None:
    """Main results table: rows are workload x configuration (the four main
    configurations, Locust generator), cells are mean +- std over runs. In
    the columns where lower is better, the lowest mean of each workload is
    printed in bold."""
    TABLES.mkdir(parents=True, exist_ok=True)
    columns = [
        ("lat_p50_ms", "p50 (ms)", 0),
        ("lat_p95_ms", "p95 (ms)", 0), ("sla_violation_pct", "SLA viol.\\ (\\%)", 1),
        ("failure_pct", "Fail (\\%)", 2), ("pods_ready_mean", "Avg pods", 1),
        ("pod_seconds", "Pod-s", 0), ("scaling_actions", "Actions", 1),
        ("scale_up_delay_s", "Up delay (s)", 1),
    ]
    lines = ["\\begin{tabular}{ll" + "r" * len(columns) + "}", "\\toprule",
             "Workload & Config & " + " & ".join(c[1] for c in columns) + " \\\\"]
    lower_better = {"lat_p50_ms", "lat_p95_ms", "sla_violation_pct", "failure_pct",
                    "pod_seconds", "scale_up_delay_s"}
    for workload in WORKLOAD_ORDER:
        sub = summary[summary["workload"] == workload].set_index("config").reindex(CONFIG_ORDER)
        best = {c: lowest(sub[f"{c}_mean"].tolist(), d) if c in lower_better else set()
                for c, _, d in columns}
        lines.append("\\midrule")
        for i, (config, row) in enumerate(sub.iterrows()):
            cells = [fmt(row[f"{c}_mean"], row[f"{c}_std"], d, i in best[c]) for c, _, d in columns]
            label = workload.capitalize() if i == 0 else ""
            lines.append(f"{label} & {config.capitalize()} & " + " & ".join(cells) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}"]
    (TABLES / "results.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")


def health_metrics(run_dir: Path, meta: dict, cl: pd.DataFrame, plan: dict) -> dict:
    """Pod health during the run: probe failures and liveness restarts (from the
    Kubernetes events), the time the HPA had no CPU value to act on, and the
    fewest ready pods after the first 30 s."""
    dur = duration_s(meta["workload"], plan)
    h = {"readiness_failures": 0, "liveness_failures": 0, "liveness_restarts": 0}
    ev_path = run_dir / "events.json"
    if not ev_path.exists():  # the first session did not save events
        h = {k: float("nan") for k in h}
    else:
        ev = json.loads(ev_path.read_text(encoding="utf-8"))
        items = ev.get("items", []) if isinstance(ev, dict) else ev
        for e in items:
            msg, n = e.get("message") or "", int(e.get("count") or 1)
            if e.get("reason") == "Unhealthy" and msg.startswith("Readiness probe failed"):
                h["readiness_failures"] += n
            elif e.get("reason") == "Unhealthy" and msg.startswith("Liveness probe failed"):
                h["liveness_failures"] += n
            elif e.get("reason") == "Killing" and "failed liveness probe" in msg:
                h["liveness_restarts"] += n
    in_run = cl[(cl["t"] >= 0) & (cl["t"] <= dur)]
    if meta.get("hpa_manifest") and len(in_run) > 1:
        gap = np.diff(in_run["t"].to_numpy(), append=dur)
        unknown = pd.to_numeric(in_run["hpa_cpu_pct"], errors="coerce").isna().to_numpy()
        h["hpa_metric_unknown_s"] = float(gap[unknown].sum())
    else:
        h["hpa_metric_unknown_s"] = float("nan")
    late = in_run[in_run["t"] >= 30]
    h["pods_ready_min"] = float(late["pods_ready"].min()) if not late.empty else float("nan")
    return h


def main() -> None:
    plan = load_plan()
    rows, series = [], []
    for run_dir in sorted(RAW.iterdir()) if RAW.exists() else []:
        if not (run_dir / "done.json").exists() or "__calibration__" in run_dir.name:
            continue
        meta, req, cl = load_run(run_dir, plan)
        row = run_metrics(meta, req, cl, plan)
        row.update(health_metrics(run_dir, meta, cl, plan))
        rows.append(row)
        series.append(timeseries(meta, req, cl, plan))
    if not rows:
        sys.exit("No finished runs found in results/raw.")

    OUT.mkdir(parents=True, exist_ok=True)
    runs = pd.DataFrame(rows).sort_values(["workload", "config", "rep"])
    runs.to_csv(OUT / "run_metrics.csv", index=False)
    pd.concat(series).to_csv(OUT / "timeseries.csv", index=False)

    metrics = [c for c in runs.columns
               if c not in ("run_id", "config", "workload", "rep", "order", "batch", "generator",
                             "cluster")]
    agg = runs.groupby(["config", "workload"])[metrics].agg(["mean", "std", "count"])
    agg.columns = [f"{a}_{b}" for a, b in agg.columns]
    summary = agg.reset_index()
    summary.to_csv(OUT / "summary.csv", index=False)
    if TESTBED_A:
        write_tables(summary)
    print(f"{len(runs)} runs analysed -> {OUT.relative_to(REPO)} and {TABLES.relative_to(REPO)}")


if __name__ == "__main__":
    main()
