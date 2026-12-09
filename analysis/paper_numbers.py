"""Every number quoted in the article text, computed from the data (revision 1).

The reviewer found two versions of the same number in the first manuscript.
To rule that out, the text no longer contains hand-typed results: each value
is a LaTeX macro defined in paper/tables/numbers.tex, which this script
writes. Run analyze.py, lifecycle.py and stats.py first.

Macro names use letters only (LaTeX does not allow digits): for example
\\mSlaFixedSteady is the mean SLA violation rate of Fixed under the steady
workload, \\loSla... and \\hiSla... the ends of its 95% confidence interval.

Usage:  python analysis/paper_numbers.py
"""

import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from batches import PILOTS, study_runs  # noqa: E402
from generators import CELLS as GEN_CELLS  # noqa: E402
from stats_util import mean_ci95, min_detectable_d  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
RAW = REPO / "results" / "raw"
OUT = REPO / "results" / "processed"
TABLES = REPO / "paper" / "tables"
PLAN = json.loads((REPO / "experiment" / "plan.json").read_text(encoding="utf-8"))

MAIN = ["fixed", "default", "responsive", "balanced"]
HPA = ["default", "responsive", "balanced"]
WORKLOADS = ["steady", "bursty", "periodic"]
CFG = {"fixed": "Fixed", "default": "Default", "responsive": "Resp", "balanced": "Bal",
       "fixed8": "FixedEight", "responsive-drain": "Drain",
       "ofat-target50": "TargetFifty", "ofat-target65": "TargetSixtyFive",
       "ofat-down60": "DownSixty", "ofat-up2": "UpTwo",
       "fixed-open": "FixedOpen", "default-open": "DefaultOpen",
       "responsive-open": "RespOpen", "balanced-open": "BalOpen"}
WL = {"steady": "Steady", "bursty": "Bursty", "periodic": "Periodic"}
METRIC = {"sla_violation_pct": ("Sla", 1), "lat_p95_ms": ("Pnf", 0), "lat_p50_ms": ("Pfifty", 0),
          "lat_p95_all_ms": ("PnfAll", 0), "lat_p99_ms": ("Pnn", 0),
          "lat_p99_all_ms": ("PnnAll", 0), "pod_seconds": ("Pods", 0),
          "pods_ready_mean": ("AvgPods", 1), "cpu_util_pct_mean": ("Util", 0),
          "failure_pct": ("Fail", 2), "failures": ("Failn", 1), "scaling_actions": ("Act", 1),
          "scale_up_delay_s": ("Delay", 0), "goodput_rps": ("Goodput", 1),
          "offered_pct": ("Offered", 1), "burst_offered_pct": ("BurstOffered", 1),
          "burst_sla_violation_pct": ("BurstSla", 1),
          "readiness_failures": ("ReadyFail", 0), "liveness_restarts": ("Restarts", 1),
          "hpa_metric_unknown_s": ("Blind", 0), "pods_ready_min": ("MinReady", 1),
          "arrival_sync_pct": ("Sync", 0)}

macros: dict[str, str] = {}


def put(name: str, value, digits: int = 1) -> None:
    assert re.fullmatch(r"[A-Za-z]+", name), name
    assert name not in macros, f"duplicate macro {name}"
    if isinstance(value, str):
        text = value
    elif value is None or (isinstance(value, float) and np.isnan(value)):
        text = "n/a"
    else:
        v = round(float(value), digits) + 0.0  # no "-0.0" after rounding
        text = f"{v:,.{digits}f}".replace(",", "{,}")
        if text.startswith("-"):
            text = "$-$" + text[1:]
    # p-values carry their relation, for use as $p\pName$: "=0.012" or "<0.001".
    if re.fullmatch(r"p[A-Z][A-Za-z]*vs[A-Za-z]*|pMax[A-Za-z]*", name):
        if text == "n/a":
            text = r"=\mathrm{n/a}"
        elif float(value) < 0.001:
            text = "<0.001"
        else:
            text = "=" + text
    macros[name] = text


def load_requests(run_dir: Path) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    t0 = float((run_dir / "requests.csv.start").read_text().strip())
    req = pd.read_csv(run_dir / "requests.csv", usecols=["start_ts", "latency_ms", "success"])
    req["t"] = req["start_ts"] - t0
    req = req[(req["t"] >= 0) & (req["t"] < PLAN["duration_s"])]
    req["viol"] = (req["success"] == 0) | (req["latency_ms"] > PLAN["sla_ms"])
    cl = pd.read_csv(run_dir / "cluster.csv")
    cl["t"] = cl["ts"] - (t0 - meta["docker_minus_host_s"])
    return meta, req, cl


def first_reach(cl: pd.DataFrame, column: str, value: float, after: float, until: float) -> float:
    sel = cl[(cl["t"] >= after) & (cl["t"] < until) & (cl[column] >= value)]
    return float(sel["t"].iloc[0] - after) if not sel.empty else np.nan


def per_run_details() -> pd.DataFrame:
    """Values that need the raw request and cluster logs (bursts, cycles, start-up)."""
    rows = []
    bursts = PLAN["workloads"]["bursty"]["bursts_s"]
    period = PLAN["workloads"]["periodic"]["period_s"]
    for run_dir in sorted(RAW.iterdir()):
        if not (run_dir / "done.json").exists() or "__calibration__" in run_dir.name:
            continue
        meta, req, cl = load_requests(run_dir)
        r = {"run_id": meta["run_id"], "config": meta["config"], "workload": meta["workload"],
             "generator": meta.get("generator", "locust")}
        if meta["workload"] == "steady":
            r["viol_first60"] = 100 * req[req["t"] < 60]["viol"].mean()
            r["viol_after60"] = 100 * req[req["t"] >= 60]["viol"].mean()
        if meta["workload"] == "bursty":
            outside = np.ones(len(req), dtype=bool)
            for k, (a, b) in enumerate(bursts, 1):
                inb = (req["t"] >= a) & (req["t"] < b)
                outside &= ~inb.to_numpy()
                r[f"viol_burst{k}"] = 100 * req[inb]["viol"].mean()
                r[f"rate_burst{k}"] = inb.sum() / (b - a)
                r[f"ten_pods_burst{k}"] = first_reach(cl, "pods_ready", 10, a, a + 270)
                before = cl[cl["t"] <= a]["spec_replicas"]
                level = before.iloc[-1] if len(before) else np.nan
                up = cl[(cl["t"] > a) & (cl["t"] < b + 90) & (cl["spec_replicas"] > level)]
                r[f"up_delay_burst{k}"] = float(up["t"].iloc[0] - a) if len(up) else np.nan
                r[f"pods_at_burst{k}"] = level
                ok = req[inb & (req["success"] == 1)]["latency_ms"]
                r[f"p50_burst{k}"] = ok.quantile(0.50)
                r[f"p95_burst{k}"] = ok.quantile(0.95)
                inc = cl[(cl["t"] >= a) & (cl["t"] < b)]
                cpu = pd.to_numeric(inc["cpu_m_total"], errors="coerce")
                r[f"cpu_per_pod_burst{k}"] = (cpu / pd.to_numeric(inc["metrics_pods"],
                                                                  errors="coerce")).mean()
                r[f"min_ready_burst{k}"] = inc["pods_ready"].min()
            r["viol_outside"] = 100 * req[outside]["viol"].mean()
            r["viol_outside_max10s"] = (req[outside].assign(b=(req[outside]["t"] // 10))
                                        .groupby("b")["viol"].mean().max() * 100)
        if meta["workload"] == "periodic":
            for k in range(3):
                sel = (req["t"] >= k * period) & (req["t"] < (k + 1) * period)
                r[f"viol_cycle{k + 1}"] = 100 * req[sel]["viol"].mean()
            # lowest number of ready pods in the troughs of cycles 2 and 3
            troughs = [cl[(cl["t"] >= k * period) & (cl["t"] < (k + 1) * period)]["pods_ready"].min()
                       for k in (1, 2)]
            r["trough_pods"] = float(np.mean(troughs))
            r["trough_pods_min"] = float(np.min(troughs))
        rows.append(r)
    return pd.DataFrame(rows)


def cell_values(runs: pd.DataFrame, config: str, workload: str, metric: str) -> pd.Series:
    return runs[(runs["config"] == config) & (runs["workload"] == workload)][metric].dropna()


def main() -> None:
    runs = pd.read_csv(OUT / "run_metrics.csv")
    main_runs = runs[runs["config"].isin(MAIN) & (runs["generator"] == "locust")]
    details = per_run_details()
    comp = pd.read_csv(OUT / "comparisons.csv")

    # Counts ---------------------------------------------------------------
    n_cell = main_runs.groupby(["config", "workload"]).size()
    put("nReps", n_cell.min(), 0)
    put("nMainRuns", len(main_runs), 0)
    put("nAllRuns", len(runs), 0)
    put("nExtraRuns", len(runs) - len(main_runs), 0)
    put("nRevisionRuns", int((runs["batch"] == "revision1").sum()), 0)
    put("nRequestsMain", main_runs["requests"].sum(), 0)
    put("nRequestsAll", runs["requests"].sum(), 0)
    put("nFailMain", main_runs["failures"].sum(), 0)
    put("pctFailMain", 100 * main_runs["failures"].sum() / main_runs["requests"].sum(), 3)
    for cfg in MAIN:
        put(f"nFail{CFG[cfg]}", main_runs[main_runs["config"] == cfg]["failures"].sum(), 0)
    put("nRunsWithFail", int((main_runs["failures"] > 0).sum()), 0)
    put("nRunsNoScaleDown", int((main_runs["scale_down_actions"] == 0).sum()), 0)
    put("nFailNoScaleDown", main_runs[main_runs["scale_down_actions"] == 0]["failures"].sum(), 0)

    # Per-cell means and 95% CIs (all configurations) ---------------------
    for (cfg, wl), g in runs.groupby(["config", "workload"]):
        if cfg not in CFG or wl not in WL:
            continue
        put(f"n{CFG[cfg]}{WL[wl]}", len(g), 0)
        for metric, (short, d) in METRIC.items():
            if metric not in g:
                continue
            m, lo, hi = mean_ci95(g[metric].dropna())
            put(f"m{short}{CFG[cfg]}{WL[wl]}", m, d)
            put(f"lo{short}{CFG[cfg]}{WL[wl]}", lo, d)
            put(f"hi{short}{CFG[cfg]}{WL[wl]}", hi, d)

    # Main effects vs fixed -----------------------------------------------
    for wl in WORKLOADS:
        fixed = cell_values(main_runs, "fixed", wl, "sla_violation_pct").mean()
        fixed_ps = cell_values(main_runs, "fixed", wl, "pod_seconds").mean()
        red = [100 * (1 - cell_values(main_runs, c, wl, "sla_violation_pct").mean() / fixed)
               for c in HPA]
        ratio = [cell_values(main_runs, c, wl, "pod_seconds").mean() / fixed_ps for c in HPA]
        put(f"redMin{WL[wl]}", min(red), 0)
        put(f"redMax{WL[wl]}", max(red), 0)
        put(f"podRatioMin{WL[wl]}", min(ratio), 1)
        put(f"podRatioMax{WL[wl]}", max(ratio), 1)
        for c in HPA:
            put(f"red{CFG[c]}{WL[wl]}", 100 * (1 - cell_values(main_runs, c, wl,
                                                                "sla_violation_pct").mean() / fixed), 0)
    for wl in WORKLOADS:
        ps = comp[(comp["study"] == "main") & (comp["metric"] == "sla_violation_pct")
                  & (comp["a"] == "fixed") & (comp["workload"] == wl)]["p_welch_holm"]
        put(f"pMaxSlaVsFixed{WL[wl]}", ps.max(), 3)
    allred = [100 * (1 - cell_values(main_runs, c, wl, "sla_violation_pct").mean()
                     / cell_values(main_runs, "fixed", wl, "sla_violation_pct").mean())
              for wl in WORKLOADS for c in HPA]
    put("redMinAll", min(allred), 0)
    put("redMaxAll", max(allred), 0)
    put("redMinSteadyPeriodic", min(allred[:3] + allred[6:]), 0)
    put("redMaxSteadyPeriodic", max(allred[:3] + allred[6:]), 0)

    # CPU per request (ms) --------------------------------------------------
    cpu_ms = 1000 * main_runs["cpu_cores_mean"] / main_runs["throughput_rps"]
    hpa_cpu = cpu_ms[main_runs["config"].isin(MAIN)]
    put("cpuMsMin", hpa_cpu.min(), 0)
    put("cpuMsMax", hpa_cpu.max(), 0)
    put("memMib", main_runs["mem_mib_per_pod_mean"].mean(), 0)
    # CPU per request by session and generator (same request, same image).
    cpu_all = 1000 * runs["cpu_cores_mean"] / runs["throughput_rps"]
    for name, sel in (("MainOld", (runs["batch"] == "main") & runs["config"].isin(MAIN)),
                      ("RevClosed", (runs["batch"] == "revision1") & (runs["generator"] == "locust")),
                      ("Open", runs["generator"] == "openloop")):
        if sel.any():
            put(f"cpuMs{name}", cpu_all[sel].mean(), 1)
    steady_ms = cpu_ms[main_runs["workload"] == "steady"].mean()
    put("steadyCores", 70 * steady_ms / 1000, 1)
    put("steadyPodsWorth", 70 * steady_ms / 1000 / 0.25, 1)

    # Failure-inclusive tail latency vs successful-only -------------------------
    put("maxPnfAllDiff", (main_runs["lat_p95_all_ms"] - main_runs["lat_p95_ms"]).max(), 0)
    put("maxPnnAllDiff", (main_runs["lat_p99_all_ms"] - main_runs["lat_p99_ms"]).max(), 0)

    # Steady start-up ---------------------------------------------------------
    d = details[details["generator"] == "locust"]
    st = d[d["workload"] == "steady"]
    first = [st[st["config"] == c]["viol_first60"].mean() for c in HPA]
    after = [st[st["config"] == c]["viol_after60"].mean() for c in HPA]
    put("firstSixtyMin", min(first), 0)
    put("firstSixtyMax", max(first), 0)
    put("afterSixtyMin", min(after), 1)
    put("afterSixtyMax", max(after), 1)
    put("afterSixtyFixed", st[st["config"] == "fixed"]["viol_after60"].mean(), 1)

    # Bursts ----------------------------------------------------------------
    bu = d[d["workload"] == "bursty"]
    for c in MAIN + ["fixed8"]:
        sub = bu[bu["config"] == c]
        if sub.empty:
            continue
        for k in (1, 2):
            put(f"burst{'One' if k == 1 else 'Two'}{CFG[c]}", sub[f"viol_burst{k}"].mean(), 1)
            put(f"rateBurst{'One' if k == 1 else 'Two'}{CFG[c]}", sub[f"rate_burst{k}"].mean(), 0)
            if c in HPA:
                put(f"tenPods{'One' if k == 1 else 'Two'}{CFG[c]}",
                    sub[f"ten_pods_burst{k}"].mean(), 0)
                put(f"upDelay{'One' if k == 1 else 'Two'}{CFG[c]}",
                    sub[f"up_delay_burst{k}"].mean(), 0)
                put(f"podsAtBurstTwo{CFG[c]}" if k == 2 else f"podsAtBurstOne{CFG[c]}",
                    sub[f"pods_at_burst{k}"].mean(), 1)
    # Open-loop bursty runs: SLA violations and fewest ready pods in each burst.
    bo = details[(details["generator"] == "openloop") & (details["workload"] == "bursty")]
    for c in sorted(bo["config"].unique()):
        sub = bo[bo["config"] == c]
        for k, word in ((1, "One"), (2, "Two")):
            put(f"burst{word}{CFG[c]}", sub[f"viol_burst{k}"].mean(), 1)
            put(f"minReadyBurst{word}{CFG[c]}", sub[f"min_ready_burst{k}"].min(), 0)
    # Latency and pod CPU inside the bursts where capacity was ample (generator check).
    for c, gen in (("fixed8", "locust"), ("fixed", "locust"), ("default", "locust"),
                   ("responsive", "locust"), ("balanced", "locust"), ("ofat-down60", "locust"),
                   ("ofat-target50", "locust"), ("ofat-target65", "locust"),
                   ("ofat-up2", "locust"), ("fixed-open", "openloop"),
                   ("balanced-open", "openloop"), ("default-open", "openloop"),
                   ("responsive-open", "openloop")):
        sub = details[(details["generator"] == gen) & (details["workload"] == "bursty")
                      & (details["config"] == c)]
        if sub.empty:
            continue
        for k, word in ((1, "One"), (2, "Two")):
            put(f"pFiftyBurst{word}{CFG[c]}", sub[f"p50_burst{k}"].mean(), 0)
            put(f"pNfBurst{word}{CFG[c]}", sub[f"p95_burst{k}"].mean(), 0)
            put(f"cpuPodBurst{word}{CFG[c]}", sub[f"cpu_per_pod_burst{k}"].mean(), 0)
    put("outsideMax", bu[bu["config"].isin(MAIN)]["viol_outside"].max(), 1)
    dd = bu[(bu["config"] == "default") & (bu["min_ready_burst2"] >= 10)]
    put("nDefaultFullSecondBurst", len(dd), 0)
    if len(dd):
        put("cpuPodBurstTwoDefaultMin", dd["cpu_per_pod_burst2"].min(), 0)
        put("cpuPodBurstTwoDefaultMax", dd["cpu_per_pod_burst2"].max(), 0)
        put("pFiftyBurstTwoDefaultMin", dd["p50_burst2"].min(), 0)
        put("pFiftyBurstTwoDefaultMax", dd["p50_burst2"].max(), 0)
        put("pNfBurstTwoDefaultMin", dd["p95_burst2"].min(), 0)
        put("pNfBurstTwoDefaultMax", dd["p95_burst2"].max(), 0)
        put("rateBurstTwoDefaultFull", dd["rate_burst2"].mean(), 0)

    # Periodic cycles -------------------------------------------------------
    pe = d[d["workload"] == "periodic"]
    for c in MAIN:
        sub = pe[pe["config"] == c]
        for k, word in ((1, "One"), (2, "Two"), (3, "Three")):
            put(f"cycle{word}{CFG[c]}", sub[f"viol_cycle{k}"].mean(), 1)
    for c in HPA:
        sub = pe[pe["config"] == c]
        put(f"trough{CFG[c]}", sub["trough_pods"].mean(), 1)
        put(f"troughMin{CFG[c]}", sub["trough_pods_min"].min(), 0)
    pe_resp = cell_values(main_runs, "responsive", "periodic", "pod_seconds").mean()
    pe_def = cell_values(main_runs, "default", "periodic", "pod_seconds").mean()
    put("periodicPodSaving", 100 * (1 - pe_resp / pe_def), 0)
    bu_resp = cell_values(main_runs, "responsive", "bursty", "pod_seconds").mean()
    bu_def = cell_values(main_runs, "default", "bursty", "pod_seconds").mean()
    put("burstyPodSaving", 100 * (1 - bu_resp / bu_def), 0)

    # Scale-up delays on the 15 s grid ------------------------------------------
    delays = main_runs[main_runs["config"].isin(HPA)]["scale_up_delay_s"].dropna()
    on_grid = ((delays - 13) % 15).apply(lambda v: min(v, 15 - v)) <= 3
    put("delayOnGridPct", 100 * on_grid.mean(), 0)
    put("nDelays", len(delays), 0)
    hp = main_runs[main_runs["config"].isin(HPA)]
    put("readyLagMax", (hp["ready_delay_s"] - hp["scale_up_delay_s"]).max(), 0)
    put("delaySpreadSteady", hp[hp["workload"] == "steady"]["scale_up_delay_s"].max()
        - hp[hp["workload"] == "steady"]["scale_up_delay_s"].min(), 1)

    # Failures vs scale-down (start-time windows, as in the first version) ------
    fpath = OUT / "failures.csv"
    if fpath.exists():
        f = pd.read_csv(fpath)
        f = f[f["config"].isin(MAIN)]
        ff = f[f["failures"] > 0]
        put("nFailNearScaleDown", ff["failures_near_scale_down"].sum(), 0)
        put("pctFailNearScaleDown", 100 * ff["failures_near_scale_down"].sum()
            / max(1, ff["failures"].sum()), 1)
        put("pctChanceScaleDown", 100 * (ff["failures"] * ff["window_coverage_pct"] / 100).sum()
            / max(1, ff["failures"].sum()), 0)

    # Lifecycle (runs with event watchers) ----------------------------------------
    lpath = OUT / "lifecycle.csv"
    if lpath.exists():
        lc = pd.read_csv(lpath)
        for name, sel in (("Main", lc["config"].isin(MAIN)),
                          ("Drain", lc["config"] == "responsive-drain"),
                          ("Open", lc["config"].str.endswith("-open")),
                          ("AllWatched", lc["config"].notna())):
            s = lc[sel]
            put(f"lc{name}Runs", len(s), 0)
            put(f"lc{name}Failures", s["failures"].sum(), 0)
            put(f"lc{name}AfterTerm", s["after_termination"].sum(), 0)
            put(f"lc{name}ReadinessDrop", s["during_readiness_drop"].sum(), 0)
            put(f"lc{name}Other", s["other"].sum(), 0)
            tot = s["failures"].sum()
            put(f"lc{name}AfterTermPct", 100 * s["after_termination"].sum() / tot if tot else np.nan, 0)
            exp = (s["failures"] * s["term_window_coverage_pct"] / 100).sum()
            put(f"lc{name}ChancePct", 100 * exp / tot if tot else np.nan, 0)
            put(f"lc{name}Terminations", s["terminations"].sum(), 0)
            put(f"lc{name}EndpointDelay", s["endpoint_removal_delay_s_median"].median(), 2)
        opath = OUT / "failure_offsets.csv"
        if opath.exists():
            offd = pd.read_csv(opath)
            offd = offd[offd["config"].isin(MAIN)].dropna(subset=["seconds_after_termination"])
            off = offd["seconds_after_termination"]
            if len(off):
                late = offd[off > 5]
                put("lcEarlyN", int((off <= 5).sum()), 0)
                put("lcLateN", len(late), 0)
                put("lcLateTimeoutN", int(late["error"].fillna("").str.contains("Timeout").sum()), 0)
                put("lcOffsetMedian", off.median(), 1)
                put("lcOffsetPctTwo", 100 * ((off >= -1) & (off <= 2)).mean(), 0)
        resp_lc = lc[lc["config"] == "responsive"]
        put("lcRespRuns", len(resp_lc), 0)
        put("lcRespFailures", resp_lc["failures"].sum(), 0)
        put("lcRespTerminations", resp_lc["terminations"].sum(), 0)
        drain = lc[lc["config"] == "responsive-drain"]
        put("lcDrainFailPerTerm", drain["failures"].sum() / max(1, drain["terminations"].sum()), 2)
        put("lcRespFailPerTerm", resp_lc["failures"].sum() / max(1, resp_lc["terminations"].sum()), 2)
        errs = {}
        for e in lc["errors"].dropna():
            for part in str(e).split(";"):
                if ":" in part:
                    k, v = part.rsplit(":", 1)
                    errs[k] = errs.get(k, 0) + int(v)
        for k, v in errs.items():
            key = re.sub(r"[^A-Za-z]", "", k)
            if key:
                put(f"err{key}", v, 0)

    # All-run error types (main experiment) -------------------------------------
    counts = {}
    for run_dir in sorted(RAW.iterdir()):
        if not (run_dir / "done.json").exists():
            continue
        meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
        if meta["config"] not in MAIN or meta.get("generator", "locust") != "locust":
            continue
        req = pd.read_csv(run_dir / "requests.csv", usecols=["success", "error"])
        for k, v in req[req["success"] == 0]["error"].fillna("").value_counts().items():
            counts[k] = counts.get(k, 0) + int(v)
    for k, v in counts.items():
        key = re.sub(r"[^A-Za-z]", "", k)
        if key:
            put(f"mainErr{key}", v, 0)

    # Runs discarded by the validity checks and repeated ------------------------
    invalid = REPO / "results" / "invalid"
    put("nInvalidRuns", len(list(invalid.iterdir())) if invalid.exists() else 0, 0)
    put("maxSamplingGap", max(json.loads((r / "meta.json").read_text(encoding="utf-8"))
                              .get("max_sampling_gap_s", 0)
                              for r in RAW.iterdir() if (r / "done.json").exists()
                              and "__calibration__" not in r.name), 2)

    # Load-generator CPU warnings ---------------------------------------------
    warned = []
    for run_dir in RAW.iterdir():
        out = run_dir / "locust_stdout.txt"
        if (run_dir / "done.json").exists() and out.exists():
            if "CPU usage above" in out.read_text(encoding="utf-8", errors="replace"):
                warned.append(run_dir.name)
    put("nGeneratorCpuWarnings", len(warned), 0)
    # Open-loop generator: how late were requests sent relative to their schedule?
    lags = []
    for run_dir in RAW.iterdir():
        if not (run_dir / "done.json").exists():
            continue
        meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
        if meta.get("generator") == "openloop":
            lags.append(pd.read_csv(run_dir / "requests.csv", usecols=["sched_lag_ms"])["sched_lag_ms"])
    if lags:
        lag = pd.concat(lags)
        put("nOpenRuns", len(lags), 0)
        put("openLagNinetyNine", lag.quantile(0.99), 1)
        put("openLagMax", lag.max(), 0)
    # Pod health (events and HPA status were recorded in the second session only).
    rev = runs[runs["batch"] == "revision1"]
    rev_closed = rev[rev["generator"] == "locust"]
    rev_main = rev_closed[rev_closed["config"].isin(MAIN)]
    rev_open = rev[rev["generator"] == "openloop"]
    for name, sel in (("RevMain", rev_main), ("RevClosed", rev_closed), ("Open", rev_open)):
        if sel.empty:
            continue
        put(f"nRuns{name}", len(sel), 0)
        put(f"nReadyFailRuns{name}", int((sel["readiness_failures"] > 0).sum()), 0)
        put(f"readyFail{name}", sel["readiness_failures"].sum(), 0)
        put(f"nRestartRuns{name}", int((sel["liveness_restarts"] > 0).sum()), 0)
        put(f"restarts{name}", sel["liveness_restarts"].sum(), 0)
        hpa_sel = sel[sel["hpa_metric_unknown_s"].notna()]
        put(f"nHpaRuns{name}", len(hpa_sel), 0)
        put(f"nBlindRuns{name}", int((hpa_sel["hpa_metric_unknown_s"] > 0).sum()), 0)
        put(f"blindMax{name}", hpa_sel["hpa_metric_unknown_s"].max(), 0)
        put(f"nReadyBelowTwo{name}", int((sel["pods_ready_min"] < 2).sum()), 0)
    # Arrival synchronisation of the closed-loop users (share of each second's
    # requests that start in its busiest 100 ms; 10% means evenly spaced).
    loc = runs[runs["generator"] == "locust"]
    opn = runs[runs["generator"] == "openloop"]
    if len(opn):
        put("syncOpenMax", opn["arrival_sync_pct"].max(), 1)
    lb = loc[loc["workload"] == "bursty"]
    put("nBurstyLocust", len(lb), 0)
    put("syncBurstyMin", lb["arrival_sync_pct"].min(), 0)
    put("syncBurstyMedian", lb["arrival_sync_pct"].median(), 0)
    put("syncLowBurstyMin", lb["arrival_sync_low_pct"].min(), 0)
    put("syncLowBurstyMedian", lb["arrival_sync_low_pct"].median(), 0)
    put("pFiftyLowBurstyMin", lb["lat_p50_low_ms"].min(), 0)
    put("pFiftyLowBurstyMax", lb["lat_p50_low_ms"].max(), 0)
    ob = opn[opn["workload"] == "bursty"]
    if len(ob):
        put("pFiftyLowOpenMax", ob["lat_p50_low_ms"].max(), 1)
    put("syncBurstOneMax", lb["arrival_sync_burst1_pct"].max(), 0)
    put("syncBurstOneMedian", lb["arrival_sync_burst1_pct"].median(), 0)
    # Second burst of the closed-loop HPA runs: runs that still had (almost) ten
    # pods against runs that had returned to two to four pods.
    hb = lb[lb["config"] != "fixed"].merge(details[["run_id", "pods_at_burst2", "p50_burst2"]],
                                           on="run_id")
    hb = hb[~hb["config"].isin(["fixed", "fixed8"])]
    keep, drop = hb[hb["pods_at_burst2"] >= 9], hb[hb["pods_at_burst2"] <= 4]
    for nm, s in (("KeepTen", keep), ("Dropped", drop)):
        put(f"n{nm}", len(s), 0)
        put(f"sync{nm}Median", s["arrival_sync_burst2_pct"].median(), 0)
        put(f"sync{nm}Min", s["arrival_sync_burst2_pct"].min(), 0)
        put(f"sync{nm}Max", s["arrival_sync_burst2_pct"].max(), 0)
        put(f"pFifty{nm}Median", s["p50_burst2"].median(), 0)
        put(f"pFifty{nm}Min", s["p50_burst2"].min(), 0)
        put(f"pFifty{nm}Max", s["p50_burst2"].max(), 0)
    put("rhoSyncPfiftyBurstTwo", hb["arrival_sync_burst2_pct"].rank().corr(hb["p50_burst2"].rank()), 2)
    # Steady main runs without synchronised arrivals (sensitivity check).
    for c in MAIN:
        s = loc[(loc["workload"] == "steady") & (loc["config"] == c)
                & (loc["arrival_sync_pct"] < 50)]
        put(f"nLoose{CFG[c]}Steady", len(s), 0)
        put(f"slaLoose{CFG[c]}Steady", s["sla_violation_pct"].mean(), 1)
    ls = loc[loc["workload"] == "steady"]
    synced = ls[ls["arrival_sync_pct"] >= 50]
    loose = ls[ls["arrival_sync_pct"] < 50]
    put("nSteadyLocust", len(ls), 0)
    put("nSteadySynced", len(synced), 0)
    put("syncSteadyLooseMax", loose["arrival_sync_pct"].max(), 0)
    put("syncSteadySyncedMin", synced["arrival_sync_pct"].min(), 0)
    put("pFiftySteadySyncedMin", synced["lat_p50_ms"].min(), 0)
    put("pFiftySteadySyncedMax", synced["lat_p50_ms"].max(), 0)
    put("pFiftySteadyLooseMin", loose["lat_p50_ms"].min(), 0)
    put("pFiftySteadyLooseMax", loose["lat_p50_ms"].max(), 0)
    put("utilSteadySyncedMin", synced["cpu_util_pct_mean"].min(), 0)
    put("utilSteadySyncedMax", synced["cpu_util_pct_mean"].max(), 0)
    put("rhoSyncPfiftySteady", ls["arrival_sync_pct"].rank().corr(ls["lat_p50_ms"].rank()), 2)
    for b, nm in (("main", "Old"), ("revision1", "New")):
        s = ls[(ls["batch"] == b) & ls["config"].isin(MAIN)]
        put(f"nSteadySynced{nm}", int((s["arrival_sync_pct"] >= 50).sum()), 0)
        put(f"nSteadyMain{nm}", len(s), 0)
    fs = ls[ls["config"] == "fixed"]
    for b, nm in (("main", "Old"), ("revision1", "New")):
        s = fs[fs["batch"] == b]
        put(f"syncFixedSteady{nm}Min", s["arrival_sync_pct"].min(), 0)
        put(f"syncFixedSteady{nm}Max", s["arrival_sync_pct"].max(), 0)

    # Effect of the warned main runs on their cell means (kept in the analysis).
    wr = main_runs[main_runs["run_id"].isin(warned)]
    put("nGeneratorCpuWarningsMain", len(wr), 0)
    if len(wr) == 1:
        r = wr.iloc[0]
        cellr = main_runs[(main_runs["config"] == r["config"]) & (main_runs["workload"] == r["workload"])]
        put("warnRunSla", r["sla_violation_pct"], 1)
        put("warnCellSla", cellr["sla_violation_pct"].mean(), 1)
        put("warnCellSlaWithout", cellr[cellr["run_id"] != r["run_id"]]["sla_violation_pct"].mean(), 1)
        put("warnRunRank", int((cellr["sla_violation_pct"] > r["sla_violation_pct"]).sum()) + 1, 0)

    # Comparisons (Holm-adjusted Welch p-values) ------------------------------
    main_cmp = comp[comp["study"] == "main"]
    sig = main_cmp[(main_cmp["metric"] == "sla_violation_pct")
                   & (main_cmp["p_welch_holm"] < 0.05)]
    put("nSigSla", len(sig), 0)
    put("nCmpSla", int((main_cmp["metric"] == "sla_violation_pct").sum()), 0)
    for _, r in main_cmp.iterrows():
        if r["metric"] not in ("sla_violation_pct", "pod_seconds", "lat_p95_ms", "lat_p95_all_ms"):
            continue
        short = METRIC[r["metric"]][0]
        base = f"{short}{CFG[r['b']]}vs{CFG[r['a']]}{WL[r['workload']]}"
        put(f"p{base}", r.get("p_welch_holm"), 3)
        put(f"d{base}", r.get("diff"), METRIC[r["metric"]][1])
        put(f"g{base}", r.get("g"), 1)
    other = comp[comp["study"].isin(["ofat", "extra"])]
    for _, r in other.iterrows():
        if r["metric"] not in METRIC or r["a"] not in CFG or r["b"] not in CFG:
            continue
        short = METRIC[r["metric"]][0]
        base = f"{short}{CFG[r['b']]}vs{CFG[r['a']]}{WL[r['workload']]}"
        if f"d{base}" in macros:
            continue
        put(f"d{base}", r.get("diff"), METRIC[r["metric"]][1])
        p = r.get("p_welch_holm", np.nan)
        put(f"p{base}", p if not pd.isna(p) else r.get("p_welch"), 3)

    # Batch check -----------------------------------------------------------------
    bpath = OUT / "batch_check.csv"
    if bpath.exists():
        b = pd.read_csv(bpath)
        if len(b):
            put("nBatchCells", len(b), 0)
            put("nBatchWithin", int(b["within_old_range"].sum()), 0)
            put("batchMaxDiff", (b["sla_new"] - b["sla_old"]).abs().max(), 1)
            put("nBatchHigher", int((b["sla_new"] > b["sla_old"]).sum()), 0)
            if "p_welch_holm" in b:
                put("nBatchSig", int((b["p_welch_holm"] < 0.05).sum()), 0)
                put("batchMinP", b["p_welch_holm"].min(), 3)
                pm = b["p_welch_holm"].min()
                put("batchMinPRel", "<0.001" if pm < 0.001 else f"={pm:.3f}")
    fp = runs[(runs["config"] == "fixed") & (runs["workload"] == "periodic")
              & (runs["generator"] == "locust")]
    for bt, nm in (("main", "Old"), ("revision1", "New")):
        put(f"utilFixedPeriodic{nm}", fp[fp["batch"] == bt]["cpu_util_pct_mean"].mean(), 0)

    # Revision 2: corrections across all comparisons, detectable effects ----------
    put("nRevisionTwoRuns", int((runs["batch"] == "revision2").sum()), 0)
    put("mdeFive", min_detectable_d(5, 5), 2)
    put("mdeTen", min_detectable_d(10, 10), 2)
    if "p_welch_bh_all" in comp:
        put("nComparisonsAll", len(comp), 0)
        put("nSigFamily", int((comp["p_welch_holm"] < 0.05).sum()), 0)
        put("nSigHolmAll", int((comp["p_welch_holm_all"] < 0.05).sum()), 0)
        put("nSigBhAll", int((comp["p_welch_bh_all"] < 0.05).sum()), 0)
        put("nSigPermHolmAll", int((comp["p_perm_holm_all"] < 0.05).sum()), 0)
        put("nSigPermBhAll", int((comp["p_perm_bh_all"] < 0.05).sum()), 0)
        sla_main = main_cmp[main_cmp["metric"] == "sla_violation_pct"]
        put("nSigSlaHolmAll", int((sla_main["p_welch_holm_all"] < 0.05).sum()), 0)
        put("nSigSlaBhAll", int((sla_main["p_welch_bh_all"] < 0.05).sum()), 0)
        # As $p\qAll...$: "=0.022" or "<0.001", like the p-value macros.
        for _, r in sla_main.iterrows():
            base = f"Sla{CFG[r['b']]}vs{CFG[r['a']]}{WL[r['workload']]}"
            for col, pre in (("p_welch_holm_all", "holmAll"), ("p_welch_bh_all", "qAll")):
                v = r[col]
                put(f"{pre}{base}", r"=\mathrm{n/a}" if pd.isna(v)
                    else ("<0.001" if v < 0.001 else f"={v:.3f}"))
        mde = sla_main["mde"].dropna()
        if len(mde):
            put("mdeSlaMin", mde.min(), 1)
            put("mdeSlaMax", mde.max(), 1)

    # Revision 2: factorial design (analysis/factorial.py) ----------------------
    fpath = OUT / "factorial.csv"
    if fpath.exists():
        fac = pd.read_csv(fpath)
        name = {"sla_violation_pct": "Sla", "pod_seconds": "Pods", "failures": "Failn",
                "lat_p95_ms": "Pnf"}
        term = {"T": "Target", "U": "Up", "D": "Down", "TU": "TargetUp", "TD": "TargetDown",
                "UD": "UpDown", "TUD": "Three"}
        for _, r in fac.iterrows():
            base = f"fx{name[r['metric']]}{term[r['term']]}"
            put(base, r["effect"], METRIC[r["metric"]][1])
            put(f"{base}P", "<0.001" if r["p_holm"] < 0.001 else f"={r['p_holm']:.3f}")
        inter = fac[fac["term"].str.len() > 1]
        put("fxNSigInteractions", int((inter["p_holm"] < 0.05).sum()), 0)
        put("fxMinPInteraction", inter["p"].min(), 2)
        sla = fac[fac["metric"] == "sla_violation_pct"]
        put("fxNSigSla", int((sla["p_holm"] < 0.05).sum()), 0)
        put("fxMinPSla", sla["p"].min(), 2)
        fx_runs = runs[runs["config"].str.startswith("fx-")]
        put("nFxReps", fx_runs.groupby("config").size().min(), 0)
        put("nFxRuns", len(fx_runs), 0)
        cells = pd.read_csv(OUT / "factorial_cells.csv").set_index("config")
        d300 = cells[cells.index.str.endswith("d300")]["pod_seconds"].mean()
        d60 = cells[cells.index.str.endswith("d60")]["pod_seconds"].mean()
        put("fxDownPodSavingPct", 100 * (d300 - d60) / d300, 0)
    rpath = OUT / "factorial_replication.csv"
    if rpath.exists():
        rep = pd.read_csv(rpath)
        put("fxRepN", len(rep), 0)
        put("fxRepPairs", rep["corner"].nunique(), 0)
        put("fxRepNSig", int((rep["p_welch_holm"] < 0.05).sum()), 0)
        put("fxRepMinP", rep["p_welch"].min(), 2)
        put("mdeFiveThree", min_detectable_d(5, 3), 2)

    testbed_b_numbers()
    robustness_numbers()
    normalised_numbers()
    power_numbers()
    open_closed_numbers()
    teastore_numbers()
    k8s_numbers()
    gen_numbers()
    equivalence_numbers()
    claim_checks()

    TABLES.mkdir(parents=True, exist_ok=True)
    lines = ["% Generated by analysis/paper_numbers.py from the raw data. Do not edit by hand."]
    lines += [f"\\newcommand{{\\{k}}}{{{v}}}" for k, v in sorted(macros.items())]
    (TABLES / "numbers.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
    details.to_csv(OUT / "run_details.csv", index=False)
    print(f"{len(macros)} macros written to {(TABLES / 'numbers.tex').relative_to(REPO)}")


def open_closed_numbers() -> None:
    """Revision 5 (co-author's point 2): open- against closed-loop generator in
    the trace and factorial experiments of testbed B, from the outputs of
    analysis/open_closed.py (prefix oc)."""
    path = B_OUT / "open_closed_cells.csv"
    if not path.exists():
        return
    cells = pd.read_csv(path)
    gen = pd.read_csv(B_OUT / "open_closed_generator.csv")
    pairs = pd.read_csv(B_OUT / "open_closed_pairs.csv")
    fx = pd.read_csv(B_OUT / "open_closed_factorial.csv")

    def p_text(p: float) -> str:
        return "<0.001" if p < 0.001 else f"={p:.3f}"

    for exp, word in (("trace", "Tr"), ("factorial", "Fx")):
        c = cells[cells["experiment"] == exp]
        cl, op = c[c["gen"] == "closed"], c[c["gen"] == "open"]
        put(f"oc{word}NClosed", int(cl["n"].sum()), 0)
        put(f"oc{word}NOpen", int(op["n"].sum()), 0)
        put(f"oc{word}ClosedSlaMin", cl["sla_violation_pct"].min(), 1)
        put(f"oc{word}ClosedSlaMax", cl["sla_violation_pct"].max(), 1)
        put(f"oc{word}OpenSlaMaxRun", op["sla_violation_pct_max_run"].max(), 2)
        put(f"oc{word}ClosedPnfMin", cl["lat_p95_all_ms"].min(), 0)
        put(f"oc{word}ClosedPnfMax", cl["lat_p95_all_ms"].max(), 0)
        put(f"oc{word}OpenPnfMax", op["lat_p95_all_ms"].max(), 0)
        put(f"oc{word}SyncClosed", (cl["arrival_sync_pct"] * cl["n"]).sum() / cl["n"].sum(), 0)
        put(f"oc{word}SyncOpen", (op["arrival_sync_pct"] * op["n"]).sum() / op["n"].sum(), 0)
        put(f"oc{word}OfferedMin", c["offered_pct"].min(), 0)
        put(f"oc{word}OpenViolReqs", op["violating_requests"].sum(), 0)
        put(f"oc{word}OpenFailReqs", op["failed_requests"].sum(), 0)
        g = gen[(gen["experiment"] == exp) & (gen["metric"] == "sla_violation_pct")]
        put(f"oc{word}GenSigSla", int((g["p_welch_holm"] < 0.05).sum()), 0)
        put(f"oc{word}GenN", len(g), 0)
        pr = pairs[(pairs["experiment"] == exp) & (pairs["metric"] == "sla_violation_pct")]
        for gname, gw in (("closed", "Closed"), ("open", "Open")):
            q = pr[pr["gen"] == gname]
            put(f"oc{word}{gw}PairsSig", int((q["p_welch_holm"] < 0.05).sum()), 0)
            put(f"oc{word}{gw}PairsN", len(q), 0)

    tr = cells[cells["experiment"] == "trace"].set_index(["gen", "config"])
    for config in ("fixed", "default", "responsive", "balanced", "predictive"):
        name = b_cfg(config)
        put(f"ocTr{name}ClosedSla", tr.loc[("closed", config), "sla_violation_pct"], 1)
        put(f"ocTr{name}ClosedPods", tr.loc[("closed", config), "pod_seconds"], 0)
        put(f"ocTr{name}OpenPods", tr.loc[("open", config), "pod_seconds"], 0)
        put(f"ocTr{name}OpenMaxPods", tr.loc[("open", config), "pods_ready_max"], 0)
        put(f"ocTr{name}ClosedMaxPods", tr.loc[("closed", config), "pods_ready_max"], 0)

    f = fx.set_index(["metric", "term"])
    for metric, mw, digits in (("sla_violation_pct", "Sla", 2), ("pod_seconds", "Pods", 0),
                               ("failures", "Failn", 1)):
        for term, tw in (("T", "Target"), ("D", "Down"), ("TD", "TargetDown")):
            r = f.loc[(metric, term)]
            put(f"ocFx{mw}{tw}Closed", r["effect_closed"], 1 if metric == "sla_violation_pct" else digits)
            put(f"ocFx{mw}{tw}Open", r["effect_open"], digits)
            put(f"ocFx{mw}{tw}DiffP", p_text(r["p_diff_holm"]))


def teastore_numbers() -> None:
    """Revision 4 (reviewer comment major 5): TeaStore as a second application
    on testbed B, from the outputs of analysis/teastore.py (prefix ts)."""
    path = B_OUT / "teastore_cells.csv"
    if not path.exists():
        return
    cells = pd.read_csv(path).set_index(["config", "workload"])
    pairs = pd.read_csv(B_OUT / "teastore_pairs.csv")
    vs = pd.read_csv(B_OUT / "teastore_vs_cpu.csv")
    st = pd.read_csv(B_OUT / "teastore_startup.csv")
    hv = pd.read_csv(B_OUT / "teastore_halves.csv")
    hpa = ["default", "responsive", "balanced"]
    wls = ["steady", "bursty", "periodic"]

    put("tsNRuns", int(cells["n"].sum()), 0)
    for (config, w), r in cells.iterrows():
        name = b_cfg(config) + B_WL[w]
        put(f"ts{name}Sla", r["sla_violation_pct"], 1)
        put(f"ts{name}Fail", r["failure_pct"], 1)
        put(f"ts{name}Pods", r["pod_seconds"], 0)
        put(f"ts{name}Offered", r["offered_pct"], 0)
        put(f"ts{name}Sync", r["arrival_sync_pct"], 0)
        put(f"ts{name}MaxPods", r["pods_ready_max"], 0)
    for w in wls:
        h = cells.loc[[(c, w) for c in hpa]]
        f = cells.loc[("fixed", w)]
        W = B_WL[w]
        put(f"tsHpa{W}SlaMin", h["sla_violation_pct"].min(), 1)
        put(f"tsHpa{W}SlaMax", h["sla_violation_pct"].max(), 1)
        put(f"tsHpa{W}FailMin", h["failure_pct"].min(), 1)
        put(f"tsHpa{W}FailMax", h["failure_pct"].max(), 1)
        put(f"tsHpa{W}OfferedMin", h["offered_pct"].min(), 0)
        put(f"tsHpa{W}OfferedMax", h["offered_pct"].max(), 0)
        put(f"tsHpa{W}SyncMin", h["arrival_sync_pct"].min(), 0)
        put(f"tsHpa{W}SyncMax", h["arrival_sync_pct"].max(), 0)
        put(f"tsHpa{W}PodRatioMin", h["pod_seconds"].min() / f["pod_seconds"], 1)
        put(f"tsHpa{W}PodRatioMax", h["pod_seconds"].max() / f["pod_seconds"], 1)
    h = cells.loc[[(c, w) for c in hpa for w in wls]]
    put("tsHpaFailMin", h["failure_pct"].min(), 1)
    put("tsHpaFailMax", h["failure_pct"].max(), 1)
    put("tsHpaOfferedMin", h["offered_pct"].min(), 0)
    put("tsHpaOfferedMax", h["offered_pct"].max(), 0)
    put("tsHpaMaxPodsMin", h["pods_ready_max"].min(), 0)
    fx = cells.loc[[("fixed", w) for w in wls]]
    put("tsFixedOfferedMin", fx["offered_pct"].min(), 0)
    put("tsFixedFailMax", fx["failure_pct"].max(), 2)

    # Pairwise tests (the main experiment's method), SLA violations.
    put("tsNComparisons", len(pairs), 0)
    put("tsNSig", int((pairs["p_welch_holm"] < 0.05).sum()), 0)
    sla = pairs[pairs["metric"] == "sla_violation_pct"]
    put("tsNSlaComparisons", len(sla), 0)
    put("tsNSlaSig", int((sla["p_welch_holm"] < 0.05).sum()), 0)
    for _, r in sla[sla["a"] == "fixed"].iterrows():
        put(f"pTs{B_WL[r['workload']]}Sla{b_cfg(r['b'])}vsFixed", r["p_welch_holm"], 3)
    for ref, word in (("cpu-original", "Orig"), ("cpu-matched", "Match")):
        v = vs[vs["reference"] == ref]
        if v.empty:
            continue
        put(f"tsAgr{word}Total", len(v), 0)
        for cls, cw in (("same", "Same"), ("opposite", "Opp"), ("only TeaStore", "OnlyTs"),
                        ("only CPU-bound", "OnlyCpu"), ("neither", "Neither")):
            put(f"tsAgr{word}{cw}", int((v["class"] == cls).sum()), 0)
        pods = v[v["metric"] == "pod_seconds"]
        put(f"tsAgr{word}TotalPods", len(pods), 0)
        put(f"tsAgr{word}SamePods", int((pods["class"] == "same").sum()), 0)

    # Failed requests during the start-up of pods added by the HPA.
    s = st[st["config"].isin(hpa)]
    put("tsStartFailures", int(s["failures"].sum()), 0)
    put("tsStartShare", 100.0 * s["failures_in_startup"].sum() / s["failures"].sum(), 0)
    put("tsStartCover", s["startup_coverage_pct"].mean(), 0)
    put("tsStartCoverMin", s["startup_coverage_pct"].min(), 0)
    put("tsStartCoverMax", s["startup_coverage_pct"].max(), 0)
    share = 100.0 * s["failures_in_startup"] / s["failures"]
    put("tsStartRunsAbove", int((share > s["startup_coverage_pct"]).sum()), 0)
    put("tsStartRuns", len(s), 0)
    put("tsNewPodsMin", s["new_pods_ready"].min(), 0)
    put("tsNewPodsMax", s["new_pods_ready"].max(), 0)

    # Halves (descriptive): run means per configuration, workload and half.
    m = hv.groupby(["config", "workload", "half"]).mean(numeric_only=True)
    for w in wls:
        W = B_WL[w]
        for half, hw in (("first", "First"), ("second", "Second")):
            hh = m.loc[[(c, w, half) for c in hpa]]
            put(f"tsHpa{W}{hw}SlaMin", hh["sla_violation_pct"].min(), 0)
            put(f"tsHpa{W}{hw}SlaMax", hh["sla_violation_pct"].max(), 0)
            put(f"tsFixed{W}{hw}Sla", m.loc[("fixed", w, half), "sla_violation_pct"], 0)
    fixed_cost = m.loc["fixed"]["web_cpu_ms_per_action"]
    hpa_cost = m.loc[hpa]["web_cpu_ms_per_action"]
    put("tsCostFixedMin", fixed_cost.min(), 1)
    put("tsCostFixedMax", fixed_cost.max(), 1)
    put("tsCostHpaMin", hpa_cost.min(), 0)
    put("tsCostHpaMax", hpa_cost.max(), 0)
    sec = m.xs("second", level="half").loc[hpa]["web_cpu_ms_per_action"]
    put("tsCostHpaSecondMin", sec.min(), 0)
    put("tsCostHpaSecondMax", sec.max(), 0)


def k8s_numbers() -> None:
    """Revision 4 (reviewer comment major 5): the main experiment on Kubernetes
    v1.35.11, from the outputs of analysis/k8s_version.py (prefix kv)."""
    path = B_OUT / "k8s_direct.csv"
    if not path.exists():
        return
    direct = pd.read_csv(path)
    vs = pd.read_csv(B_OUT / "k8s_vs_main.csv")
    equiv = pd.read_csv(B_OUT / "k8s_equiv.csv")
    cells = pd.read_csv(B_OUT / "k8s_cells.csv")
    hpa = ["default", "responsive", "balanced"]

    put("kvNRuns", int(cells.loc[cells["version"] == "1.35.11", "n"].sum()), 0)
    put("kvNRefPerCell", int(cells.loc[cells["version"] == "1.37.0", "n"].min()), 0)
    put("kvNDirect", len(direct), 0)
    put("kvNDirectSig", int((direct["p_welch_holm"] < 0.05).sum()), 0)
    put("kvMinDirectP", direct["p_welch_holm"].min(), 3)
    sla = direct[direct["metric"] == "sla_violation_pct"]
    put("kvMaxSlaDiffHpa", sla[sla["config"].isin(hpa)]["diff"].abs().max(), 1)
    put("kvMaxSlaDiffFixed", sla[sla["config"] == "fixed"]["diff"].abs().max(), 1)
    pods = direct[(direct["metric"] == "pod_seconds") & direct["config"].isin(hpa)]
    put("kvMaxPodsDiffPct", (100 * pods["diff"].abs() / pods["mean_a"]).max(), 0)

    for prefix, sub in [("kvAgr", vs), ("kvAgrSla", vs[vs["metric"] == "sla_violation_pct"])]:
        n = sub["class"].value_counts()
        put(f"{prefix}Total", len(sub), 0)
        for key, cls in [("Same", "same"), ("Opp", "opposite"), ("OnlyOld", "only v1.35"),
                         ("OnlyNew", "only v1.37"), ("Neither", "neither")]:
            put(f"{prefix}{key}", int(n.get(cls, 0)), 0)

    sla_vs = vs[vs["metric"] == "sla_violation_pct"]
    one = sla_vs[sla_vs["class"].isin(["only v1.35", "only v1.37"])]
    put("kvAgrSlaOneOnly", len(one), 0)
    assert one["workload"].eq("periodic").all(), "text: one-version SLA results all periodic"
    bursty = sla_vs[(sla_vs["workload"] == "bursty") & (sla_vs["a"] == "fixed")]
    assert ((bursty["class"] == "same") & (bursty["diff_135"] < 0)).all(), \
        "text: under bursts every HPA configuration beat four fixed pods on both versions"

    put("kvEqTests",int(equiv.groupby("metric").size().max()), 0)
    for key, m in [("Sla", "sla_violation_pct"), ("Lat", "lat_p95_ms"), ("Pods", "pod_seconds")]:
        g = equiv[equiv["metric"] == m]
        put(f"kvEq{key}Shown", int(g["shown"].sum()), 0)
    g = equiv[equiv["metric"] == "sla_violation_pct"]
    put("kvEqSlaCiMax", g[["ci90_lo", "ci90_hi"]].abs().to_numpy().max(), 1)


def gen_numbers() -> None:
    """Revision 4 (major comments 1 and 3): load generators and the matched
    load on testbed B, from the outputs of analysis/generators.py (prefixes
    gn: generators, mx: matched load)."""
    path = B_OUT / "gen_cells.csv"
    if not path.exists():
        return
    cl = pd.read_csv(path)
    load_w = {"original": "Orig", "matched": "Matched"}
    gen_w = {"locust": "Locust", "even": "Even", "poisson": "Poisson", "k6": "Ksix"}
    cfg_w = {"fixed": "Fixed", "default": "Default", "responsive": "Resp", "balanced": "Bal"}
    wl_w = {"steady": "Steady", "bursty": "Bursty", "periodic": "Periodic"}
    met = {"sla_violation_pct": ("Sla", 1), "lat_p95_all_ms": ("PnfAll", 0),
           "pod_seconds": ("Pods", 0), "failures": ("Failn", 0), "arrival_sync_pct": ("Sync", 0),
           "pods_ready_max": ("MaxPods", 1), "offered_pct": ("Offered", 1)}
    assert set(cl["n"]) <= {5, 10}, "unexpected run count per cell"
    for _, r in cl.iterrows():
        base = f"gn{load_w[r['load']]}{gen_w[r['generator']]}{cfg_w[r['config']]}{wl_w[r['workload']]}"
        for m, (short, d) in met.items():
            put(base + short, r[m], d)
    hpa = cl[cl["config"] != "fixed"]
    for ld, lw in load_w.items():
        for g, gw in gen_w.items():
            x = cl[(cl["load"] == ld) & (cl["generator"] == g)]
            put(f"gn{lw}{gw}NRuns", int(x["n"].sum()), 0)
            for w, ww in wl_w.items():
                h = hpa[(hpa["load"] == ld) & (hpa["generator"] == g) & (hpa["workload"] == w)]
                put(f"gn{lw}{gw}{ww}HpaSlaMin", h["sla_violation_pct"].min(), 1)
                put(f"gn{lw}{gw}{ww}HpaSlaMax", h["sla_violation_pct"].max(), 1)
    # Open-loop generators together (even, Poisson, k6), per load and workload.
    opn = cl[cl["generator"] != "locust"]
    for ld, lw in load_w.items():
        for w, ww in wl_w.items():
            o = opn[(opn["load"] == ld) & (opn["workload"] == w)]
            oh, of = o[o["config"] != "fixed"], o[o["config"] == "fixed"]
            put(f"gn{lw}Open{ww}HpaSlaMin", oh["sla_violation_pct"].min(), 1)
            put(f"gn{lw}Open{ww}HpaSlaMax", oh["sla_violation_pct"].max(), 1)
            put(f"gn{lw}Open{ww}FixedSlaMin", of["sla_violation_pct"].min(), 1)
            put(f"gn{lw}Open{ww}FixedSlaMax", of["sla_violation_pct"].max(), 1)
            lh = hpa[(hpa["load"] == ld) & (hpa["generator"] == "locust") & (hpa["workload"] == w)]
            put(f"gn{lw}Locust{ww}HpaSyncMin", lh["arrival_sync_pct"].min(), 0)
            put(f"gn{lw}Locust{ww}HpaSyncMax", lh["arrival_sync_pct"].max(), 0)
    put("gnOrigOpenMaxSlaNonBursty",
        opn[(opn["load"] == "original") & (opn["workload"] != "bursty")]["sla_violation_pct_max"].max(), 2)

    tm = pd.read_csv(B_OUT / "gen_timing.csv")
    for _, r in tm.iterrows():
        base = f"gn{load_w[r['load']]}{gen_w[r['generator']]}"
        put(base + "OfferedMin", r["offered_min"], 1)
        put(base + "SyncMean", r["sync_mean"], 0)
    o = tm[tm["generator"] != "locust"]
    put("gnOpenOfferedMin", o["offered_min"].min(), 0)
    put("gnOpenSyncMin", o["sync_mean"].min(), 0)
    put("gnOpenSyncMax", o["sync_mean"].max(), 0)
    lag = tm[tm["generator"].isin(["even", "poisson"])]
    put("gnLagNinetyNine", lag["lag_p99_ms"].max(), 1)
    put("gnLagMax", lag["lag_max_ms"].max(), 0)

    # Collapse of open-loop runs at the matched load (explanation found after
    # looking at the results): runs with no ready pod at some sample.
    runs = pd.read_csv(B_OUT / "run_metrics.csv", low_memory=False)
    sel = []
    for (ld, g), (batch, csuf, wsuf) in GEN_CELLS.items():
        r = runs[(runs["batch"] == batch)
                 & runs["config"].isin([c + csuf for c in MAIN])
                 & runs["workload"].isin([w + wsuf for w in WORKLOADS])].copy()
        r["base"] = r["config"].str.slice(0, -len(csuf)) if csuf else r["config"]
        sel.append(r.assign(load=ld, gen=g))
    sel = pd.concat(sel, ignore_index=True)
    sel["no_ready"] = sel["pods_ready_min"] == 0
    put("gnNoReadyLocust", int(sel[sel["gen"] == "locust"]["no_ready"].sum()), 0)
    put("gnNoReadyOrig", int(sel[sel["load"] == "original"]["no_ready"].sum()), 0)
    mo = sel[(sel["load"] == "matched") & (sel["gen"] != "locust")]
    for w, ww in wl_w.items():
        h = mo[(mo["base"] != "fixed") & (mo["workload"] == w + "-eq")]
        f = mo[(mo["base"] == "fixed") & (mo["workload"] == w + "-eq")]
        put(f"gnMatchedOpen{ww}HpaRuns", len(h), 0)
        put(f"gnMatchedOpen{ww}HpaNoReady", int(h["no_ready"].sum()), 0)
        put(f"gnMatchedOpen{ww}FixedRuns", len(f), 0)
        put(f"gnMatchedOpen{ww}FixedNoReady", int(f["no_ready"].sum()), 0)
    st = mo[(mo["base"] != "fixed") & (mo["workload"] == "steady-eq")]
    col, ok = st[st["no_ready"]], st[~st["no_ready"]]
    put("gnCollapseFailMin", col["failures"].min(), 0)
    put("gnCollapseFailMax", col["failures"].max(), 0)
    put("gnCollapseSlaMin", col["sla_violation_pct"].min(), 0)
    put("gnCollapseSlaMax", col["sla_violation_pct"].max(), 0)
    put("gnCollapseUnknownMax", col["hpa_metric_unknown_s"].max(), 0)
    put("gnCollapseRestartRuns", int((col["liveness_restarts"] > 0).sum()), 0)
    put("gnCollapseN", len(col), 0)
    put("gnSteadyOkSlaMin", ok["sla_violation_pct"].min(), 0)
    put("gnSteadyOkSlaMax", ok["sla_violation_pct"].max(), 0)
    put("gnSteadyOkUpDelay", ok["scale_up_delay_s"].median(), 0)
    lsteady = sel[(sel["load"] == "matched") & (sel["gen"] == "locust") & (sel["base"] != "fixed")
                  & (sel["workload"] == "steady-eq")]
    put("gnSteadyLocustUpDelay", lsteady["scale_up_delay_s"].median(), 0)
    put("gnLocustLivenessFailures", int(sel[sel["gen"] == "locust"]["liveness_failures"].sum()), 0)

    # Run counts of the revision-4 and -5 batches on testbed B.
    words = {"r4_eq": "Eq", "r4_eq_open": "EqOpen", "r4_k6": "Ksix", "r4_poisson": "Poisson",
             "r4_explore": "Explore", "r4_long": "Long", "r4_predictive": "Predictive",
             "r4_equiv": "Equiv", "r4_bridge": "Bridge", "r4_k8s135": "Kubeold",
             "r5_open_trace": "OpenTrace", "r5_open_factorial": "OpenFx"}
    for b, w in words.items():
        put(f"rN{w}Runs", int((runs["batch"] == b).sum()), 0)
    pilots = runs["batch"].isin(PILOTS)
    put("rNPilotRuns", int(pilots.sum()), 0)
    put("tbNRunsAll", len(runs), 0)
    put("tbNRunsStudy", int((~pilots).sum()), 0)
    put("rNRevRuns", int(((~runs["batch"].str.startswith("aws_")) & ~pilots).sum()), 0)

    # Agreement between generators (and between loads): counts per class.
    ag = pd.read_csv(B_OUT / "gen_agreement.csv")
    cls_w = {"same": "Same", "opposite": "Opp", "only first": "OnlyFirst",
             "only second": "OnlySecond", "neither": "Neither"}
    lat = {"sla_violation_pct", "lat_p95_all_ms"}
    for (first, second), g in ag.groupby(["first", "second"]):
        l1, g1 = first.split("/")
        l2, g2 = second.split("/")
        if l1 == l2:
            name = f"gnAgr{load_w[l1]}{gen_w[g1]}{gen_w[g2]}"
        else:
            name = f"gnAgr{gen_w[g1]}OrigMatched"
        put(name + "Total", len(g), 0)
        for k, w in cls_w.items():
            put(name + w, int((g["agreement"] == k).sum()), 0)
            put(name + "Lat" + w, int(((g["agreement"] == k) & g["metric"].isin(lat)).sum()), 0)
            put(name + "Pods" + w, int(((g["agreement"] == k)
                                         & (g["metric"] == "pod_seconds")).sum()), 0)
        put(name + "LatTotal", int(g["metric"].isin(lat).sum()), 0)
        put(name + "PodsTotal", int((g["metric"] == "pod_seconds").sum()), 0)
    opn_pairs = ag[ag["first"].str.endswith("even")]   # even vs Poisson, even vs k6
    put("gnOpenPairsOppLat", int(((opn_pairs["agreement"] == "opposite")
                                  & opn_pairs["metric"].isin(lat)).sum()), 0)
    put("gnOpenPairsOppPods", int(((opn_pairs["agreement"] == "opposite")
                                   & (opn_pairs["metric"] == "pod_seconds")).sum()), 0)
    put("gnOpenPairsN", len(opn_pairs), 0)
    put("gnOpenPairsLatN", int(opn_pairs["metric"].isin(lat).sum()), 0)
    put("gnOpenPairsPodsN", int((opn_pairs["metric"] == "pod_seconds").sum()), 0)
    put("gnOpenPairsOpp", int((opn_pairs["agreement"] == "opposite").sum()), 0)
    mlo = ag[(ag["first"] == "matched/locust")]
    put("gnMatchedLocustOpenOppLat", int(((mlo["agreement"] == "opposite")
                                          & mlo["metric"].isin(lat)).sum()), 0)

    # Matched load against testbed A (major comment 1), next to the original load.
    for fname, word in (("a_vs_b.csv", "orig"), ("eq_vs_a.csv", "mx")):
        m = pd.read_csv(B_OUT / fname)
        pre = "mxOrig" if word == "orig" else "mx"
        put(pre + "AgrTotal", len(m), 0)
        for k, w in (("same", "Same"), ("opposite", "Opp"), ("only A", "OnlyA"),
                     ("only B", "OnlyB"), ("neither", "Neither")):
            put(pre + "Agr" + w, int((m["agreement"] == k).sum()), 0)
        ob = m[m["agreement"] == "only B"]
        flip = int((np.sign(ob["diff_A"]) != np.sign(ob["diff_B"])).sum())
        put(pre + "AgrOnlyBFlip", flip, 0)
        put(pre + "NFlip", flip + int((m["agreement"] == "opposite").sum()), 0)
        put(pre + "SignSame", int((np.sign(m["diff_A"]) == np.sign(m["diff_B"])).sum()), 0)
        s = m[m["metric"] == "sla_violation_pct"]
        put(pre + "AgrSlaTotal", len(s), 0)
        put(pre + "SlaSignSame", int((np.sign(s["diff_A"]) == np.sign(s["diff_B"])).sum()), 0)
        for k, w in (("same", "Same"), ("opposite", "Opp"), ("only A", "OnlyA"),
                     ("only B", "OnlyB"), ("neither", "Neither")):
            put(pre + "AgrSla" + w, int((s["agreement"] == k).sum()), 0)
    rl = pd.read_csv(B_OUT / "gen_load.csv")
    mx = rl[rl["load"] == "matched"]
    put("mxPeakDemandMin", mx[mx["workload"] != "steady"]["demand_hi"].min(), 1)
    put("mxPeakDemandMax", mx[mx["workload"] != "steady"]["demand_hi"].max(), 1)
    put("mxFixedUtilMax", mx["util_fixed"].max(), 0)
    for w, ww in wl_w.items():
        put(f"mx{ww}Demand", mx[mx["workload"] == w]["demand_hi"].iloc[0], 1)
        f8 = runs[(runs["batch"] == "r4_equiv") & (runs["config"] == "fixed8")
                  & (runs["workload"] == w + "-eq")]
        put(f"mxFixedEight{ww}Sla", f8["sla_violation_pct"].mean(), 1)
        put(f"mxFixedEight{ww}Sync", f8["arrival_sync_pct"].mean(), 0)
        put(f"mxFixedEight{ww}N", len(f8), 0)
    put("mxMsMin", mx["cpu_ms"].min(), 1)
    put("mxMsMax", mx["cpu_ms"].max(), 1)
    plan_b = json.loads((REPO / "experiment" / "plan_aws.json").read_text(encoding="utf-8"))
    u = plan_b["workloads"]["steady-eq"]["users"]
    put("mxUsersSteady", u["steady"], 0)
    put("mxUsersBase", u["base"], 0)
    put("mxUsersPeak", u["peak"], 0)
    put("mxFactor", u["steady"] / plan_b["users"]["steady"], 2)
    # Claims in the text, checked here.
    lm = cl[(cl["load"] == "matched") & (cl["generator"] == "locust") & (cl["workload"] == "steady")]
    assert lm.loc[lm["config"] == "fixed", "sla_violation_pct"].iloc[0] > lm[
        lm["config"] != "fixed"]["sla_violation_pct"].max(), "Locust, matched steady: Fixed worst"
    om = opn[(opn["load"] == "matched") & (opn["workload"] == "steady")]
    assert om.loc[om["config"] == "fixed", "sla_violation_pct"].max() < om[
        om["config"] != "fixed"]["sla_violation_pct"].min(), "open loop, matched steady: Fixed best"
    pm = cl[(cl["load"] == "matched") & (cl["workload"] == "periodic")]
    for g, x in pm.groupby("generator"):
        assert x.loc[x["config"] == "fixed", "sla_violation_pct"].iloc[0] == x[
            "sla_violation_pct"].max(), f"matched periodic, {g}: Fixed worst"


def equivalence_numbers() -> None:
    """Revision 4: equivalence and non-inferiority tests (analysis/equivalence.py,
    Table S12), prefix eqv."""
    path = OUT / "equivalence.csv"
    if not path.exists():
        return
    e = pd.read_csv(path)
    sw = {"fixed8": "FixedEight", "drain": "Drain", "ofat": "Ofat", "open": "Open",
          "bridge": "Bridge", "k8s": "Kubes", "k6": "Ksix"}
    mw = {"sla_violation_pct": "Sla", "lat_p95_ms": "Pnf", "pod_seconds": "Pods",
          "failure_pct": "FailPct", "goodput_rps": "Goodput"}
    for (sid, bed), g in e.groupby(["statement", "testbed"]):
        base = f"eqv{sw[sid]}{bed}"
        put(base + "Tests", len(g), 0)
        put(base + "Shown", int(g["shown"].sum()), 0)
        for m, x in g.groupby("metric"):
            put(base + mw[m] + "Tests", len(x), 0)
            put(base + mw[m] + "Shown", int(x["shown"].sum()), 0)
    f8 = e[(e["statement"] == "fixed8") & (e["testbed"] == "B")]
    eq = f8["workload"].str.endswith("-eq")
    for word, x in (("Orig", f8[~eq]), ("Matched", f8[eq])):
        put(f"eqvFixedEightB{word}Tests", len(x), 0)
        put(f"eqvFixedEightB{word}Shown", int(x["shown"].sum()), 0)
        s = x[x["metric"] == "sla_violation_pct"]
        put(f"eqvFixedEightB{word}SlaTests", len(s), 0)
        put(f"eqvFixedEightB{word}SlaShown", int(s["shown"].sum()), 0)
    ms = f8[eq & (f8["metric"] == "sla_violation_pct")]
    put("eqvFixedEightMatchedWorseMin", (ms["mean_cmp"] - ms["mean_ref"]).min(), 1)
    put("eqvFixedEightMatchedWorseMax", (ms["mean_cmp"] - ms["mean_ref"]).max(), 1)
    assert (ms["ci90_lo"] > 0).all(), "fixed8 at the matched load: worse in every test"
    br = e[e["statement"] == "bridge"]
    s = br[br["metric"] == "sla_violation_pct"]
    put("eqvBridgeN", int(br["n_cmp"].max()), 0)
    put("eqvBridgeMaxSlaDiff", (s["mean_cmp"] - s["mean_ref"]).abs().max(), 1)
    p = br[br["metric"] == "pod_seconds"]
    put("eqvBridgeMaxPodsDiffPct",
        (100 * (p["mean_cmp"] - p["mean_ref"]).abs() / p["mean_ref"]).max(), 0)
    k6 = e[e["statement"] == "k6"]
    put("eqvKsixShownBothZero", int((k6["shown"] & (k6["metric"] == "sla_violation_pct")
                                     & (k6["mean_ref"] == 0) & (k6["mean_cmp"] == 0)).sum()), 0)


def power_numbers() -> None:
    """Revision 5 (co-author's point 3): power of the main comparisons, from
    results/processed/power.csv (analysis/power.py)."""
    path = OUT / "power.csv"
    if not path.exists():
        return
    pw = pd.read_csv(path)
    for bed in ("A", "B"):
        g = pw[pw["testbed"] == bed]
        large = g[(~g["significant"]) & (g["d_observed"].abs() >= 0.8)]
        put(f"pow{bed}N", len(g), 0)
        put(f"pow{bed}NSig", int(g["significant"].sum()), 0)
        put(f"pow{bed}NLarge", len(large), 0)
        if len(large):
            put(f"pow{bed}NeedMed", large["n80"].median(), 0)
            put(f"pow{bed}NeedMax", large["n80"].max(), 0)
            put(f"pow{bed}NeedHolmMed", large["n80_holm"].median(), 0)
            put(f"pow{bed}NeedHolmMax", large["n80_holm"].max(), 0)


def normalised_numbers() -> None:
    """Revision 4: relative load on the two testbeds (analysis/normalise.py)."""
    path = OUT / "load_norm.csv"
    if not path.exists():
        return
    n = pd.read_csv(path)
    a, b = n[n["testbed"] == "A"], n[n["testbed"] == "B"]
    put("normMsA", a["cpu_ms"].mean(), 1)
    put("normMsB", b["cpu_ms"].mean(), 1)
    put("normRatioPct", 100 * b["cpu_ms"].mean() / a["cpu_ms"].mean(), 0)
    for t, d in (("A", a), ("B", b)):
        put(f"normSteadyDemand{t}", d[d["workload"] == "steady"]["demand_hi"].iloc[0], 1)
        put(f"normPeakDemand{t}", d["demand_hi"].max(), 1)
        put(f"normFixedUtilMax{t}", d["util_fixed"].max(), 0)
    hpa_b = b[["util_default", "util_responsive", "util_balanced"]]
    put("normHpaUtilMaxB", hpa_b.max().max(), 0)
    m = pd.read_csv(OUT / "disagreement.csv")
    put("normNSigEither", len(m), 0)
    put("normNSameDir", int((~m["flip"]).sum()), 0)
    put("normNOnlyBSame", int(((m["agreement"] == "only B") & ~m["flip"]).sum()), 0)
    put("normNFlip", int(m["flip"].sum()), 0)
    put("normNFlipFixed", int((m["flip"] & m["fixed"]).sum()), 0)


def robustness_numbers() -> None:
    """Revision 3: sensitivity of the main comparisons (analysis/robustness.py)."""
    path = OUT / "robustness.csv"
    if not path.exists():
        return
    r = pd.read_csv(path)
    r["sig"] = r["sig"].astype(bool)
    a, b = r[r["testbed"] == "A"], r[r["testbed"] == "B"]
    sa, sb = a[a["sig"]], b[b["sig"]]
    put("robANComp", len(a), 0)
    put("robANSig", len(sa), 0)
    put("robANWarned", int(a["n_warned"].iloc[0]), 0)
    put("robANoWarned", int(sa["kept_no_warned"].sum()), 0)
    put("robANoWarnedMaxP", sa["p_holm_no_warned"].max(), 3)
    put("robASession", int(sa["kept_session_adj"].sum()), 0)
    put("robASessionNew", int(a["new_session_adj"].sum()), 0)
    put("robABoth", int(sa["kept_both_sessions"].astype(bool).sum()), 0)
    put("robASync", int(sa["kept_sync_adj"].sum()), 0)
    put("robBNSig", len(sb), 0)
    put("robBNWarned", int(b["n_warned"].iloc[0]), 0)
    est = sb[sb["p_holm_sync_adj"].notna()]
    put("robBSyncN", len(est), 0)
    put("robBSyncKept", int(est["kept_sync_adj"].sum()), 0)
    same = np.sign(sb["diff_open_loop"]) == np.sign(sb["diff"])
    put("robBOpenSign", int(same.sum()), 0)
    put("robBOpenSig", int(sb["kept_open_loop"].sum()), 0)
    lat = sb["metric"].isin(["sla_violation_pct", "lat_p95_ms", "lat_p95_all_ms", "goodput_rps"])
    put("robBOpenLatN", int(lat.sum()), 0)
    put("robBOpenLatSig", int(sb[lat]["kept_open_loop"].sum()), 0)
    fail = sb["metric"] == "failure_pct"
    put("robBFailN", int(fail.sum()), 0)
    put("robBFailOpenSign", int(same[fail].sum()), 0)
    pods = sb["metric"] == "pod_seconds"
    put("robBPodsN", int(pods.sum()), 0)
    put("robBPodsOpenSig", int(sb[pods]["kept_open_loop"].sum()), 0)
    put("robBPodsOpenSign", int(same[pods].sum()), 0)


B_OUT = REPO / "results" / "testbed_b" / "processed"
B_CFG = {"fixed": "Fixed", "default": "Default", "responsive": "Resp", "balanced": "Bal",
         "predictive": "Pred", "fixed8": "FixedEight", "responsive-drain": "Drain",
         "responsive-drain-slow": "DrainSlow", "predictive-slow": "PredSlow",
         "predictive-h60": "PredSixty", "predictive-slow-h90": "PredSlowNinety"}
B_WL = {"steady": "Steady", "bursty": "Bursty", "periodic": "Periodic", "trace": "Trace",
        "bursty-60": "Long"}
B_METRIC = {"sla_violation_pct": ("Sla", 1), "lat_p95_all_ms": ("PnfAll", 0),
            "pod_seconds": ("Pods", 0), "failures": ("Failn", 1),
            "pods_ready_max": ("MaxPods", 1), "arrival_sync_pct": ("Sync", 0),
            "ready_delay_s": ("ReadyDelay", 0), "scale_up_delay_s": ("Delay", 0),
            "cpu_util_pct_mean": ("Util", 0), "offered_pct": ("Offered", 1),
            "cpu_cores_mean": ("Cores", 2), "lat_p50_ms": ("Pfifty", 0)}
PRICE_NODE_HOUR = 0.08479  # c7i-flex.large, Linux on-demand, ap-south-1 (US$ per hour)


def b_cfg(config: str) -> str:
    if config in B_CFG:
        return B_CFG[config]
    for suffix, word in (("-open", "Open"), ("-io", "Io"), ("-mem", "Mem"), ("-slow", "Slow")):
        if config.endswith(suffix):
            return B_CFG[config[: -len(suffix)]] + word
    raise KeyError(config)


def testbed_b_numbers() -> None:
    """Revision 2: macros for testbed B (prefix tb), from the outputs of
    analyze.py, factorial.py and testbed_b.py run with the testbed-B paths."""
    if not (B_OUT / "run_metrics.csv").exists():
        return
    runs_all = pd.read_csv(B_OUT / "run_metrics.csv")
    # tbNRuns: the first campaign on testbed B (batches aws_*, 29 November to
    # 2 December 2026); the revision-4 and -5 batches have their own counts.
    put("tbNRuns", int(runs_all["batch"].str.startswith("aws_").sum()), 0)
    runs = study_runs(runs_all)
    for batch, word in (("aws_main", "Main"), ("aws_open", "Open"), ("aws_factorial", "Fx"),
                        ("aws_baselines", "Base"), ("aws_workloads", "Work"),
                        ("aws_trace", "Trace"), ("aws_long", "Long")):
        put(f"tbN{word}Runs", int((runs["batch"] == batch).sum()), 0)
    main = runs[runs["batch"] == "aws_main"]
    put("nRepsB", main.groupby(["config", "workload"]).size().min(), 0)
    put("priceNodeHour", f"US\\${PRICE_NODE_HOUR:.4f}")
    plan_b = json.loads((REPO / "experiment" / "plan_aws.json").read_text(encoding="utf-8"))
    put("ioMs", plan_b["configs"]["default-io"]["env"]["IO_MS"])
    put("ioRounds", "{,}".join(f"{int(plan_b['configs']['default-io']['env']['IO_ROUNDS']):,}"
                               .split(",")))
    put("memMb", plan_b["configs"]["default-mem"]["env"]["MEM_MB"])
    put("startupDelayS", plan_b["configs"]["default-slow"]["env"]["STARTUP_DELAY_S"])
    meta = [json.loads(p.read_text(encoding="utf-8"))
            for p in (REPO / "results" / "testbed_b" / "raw").glob("*/meta.json")]
    put("tbMaxGap", max(m["max_sampling_gap_s"] for m in meta), 1)
    put("tbRestartRuns", sum(m["control_plane_restarts_before"] != m["control_plane_restarts_after"]
                             for m in meta), 0)

    # Means per configuration and workload (main configurations: aws_main only).
    for (config, workload), g in runs.groupby(["config", "workload"]):
        if config.startswith("fx-") or workload not in B_WL:
            continue
        # Other generators (k6, open loop at other arrivals) are reported by
        # generators.py; their configurations have no tb macro.
        if config.endswith(("-k6", "-open-even", "-open-poisson")):
            continue
        if config in MAIN and workload in WORKLOADS:
            g = g[g["batch"] == "aws_main"]
        name = f"tb{b_cfg(config)}{B_WL[workload]}"
        for metric, (short, digits) in B_METRIC.items():
            put(name + short, g[metric].mean(), digits)
        nodes, nodes_ca = g["node_seconds"].mean(), g["node_seconds_ca"].mean()
        dur = 3600.0 if workload == "bursty-60" else 600.0
        put(name + "Nodes", nodes / dur, 2)
        put(name + "NodesCa", nodes_ca / dur, 2)
        put(name + "Usd", PRICE_NODE_HOUR * nodes / dur, 3)
        put(name + "UsdCa", PRICE_NODE_HOUR * nodes_ca / dur, 3)
    # Revision 4: ranges over the HPA configurations of the request-type and
    # long-run batches (ten and five runs per configuration).
    for word, wl, suffix in (("Io", "bursty", "-io"), ("Mem", "bursty", "-mem"),
                             ("Long", "bursty-60", ""), ("Slow", "bursty", "-slow")):
        hs = [c + suffix for c in MAIN[1:]]
        m = runs[runs["config"].isin(hs) & (runs["workload"] == wl)].groupby("config")
        put(f"tb{word}HpaSlaMin", m["sla_violation_pct"].mean().min(), 1)
        put(f"tb{word}HpaSlaMax", m["sla_violation_pct"].mean().max(), 1)
        put(f"tb{word}HpaPnfAllMin", m["lat_p95_all_ms"].mean().min(), 0)
        put(f"tb{word}NPerConfig", int(m.size().min()), 0)
        assert m.size().min() == m.size().max()
    opn = runs[runs["batch"] == "aws_open"]
    put("tbOpenMaxSla", opn["sla_violation_pct"].max(), 1)
    put("tbOpenMaxPnfAll", opn.groupby(["config", "workload"])["lat_p95_all_ms"].mean().max(), 0)
    put("tbSyncClosed", main["arrival_sync_pct"].mean(), 0)
    put("tbSyncOpen", opn["arrival_sync_pct"].mean(), 0)
    put("tbClosedMinPnfAll", main.groupby(["config", "workload"])["lat_p95_all_ms"].mean().min(), 0)

    cpr = pd.read_csv(B_OUT / "cost_per_request.csv")
    for t in ("A", "B"):
        c = cpr[cpr["testbed"] == t]["mean"]
        put(f"cpuMs{t}Min", c.min(), 1)
        put(f"cpuMs{t}Max", c.max(), 1)

    avb = pd.read_csv(B_OUT / "a_vs_b.csv")
    put("agrTotal", len(avb), 0)
    for key, word in (("same", "Same"), ("opposite", "Opp"), ("only A", "OnlyA"),
                      ("only B", "OnlyB"), ("neither", "Neither")):
        put(f"agr{word}", int((avb["agreement"] == key).sum()), 0)
    only_b = avb[avb["agreement"] == "only B"]
    put("agrOnlyBFlip", int((np.sign(only_b["diff_A"]) != np.sign(only_b["diff_B"])).sum()), 0)
    opp = avb[avb["agreement"] == "opposite"]
    put("agrOppNotPods", int((opp["metric"] != "pod_seconds").sum()), 0)
    comp = pd.read_csv(B_OUT / "comparisons.csv")
    put("tbNComparisons", len(comp), 0)
    put("tbNSigFamily", int((comp["p_welch_holm"] < 0.05).sum()), 0)
    put("tbNSigHolmAll", int((comp["p_welch_holm_all"] < 0.05).sum()), 0)
    put("tbNSigBhAll", int((comp["p_welch_bh_all"] < 0.05).sum()), 0)
    put("tbNSigPermFamily", int((comp["p_perm_holm"] < 0.05).sum()), 0)
    sla_b = comp[comp["metric"] == "sla_violation_pct"]
    put("tbMdeSlaMin", sla_b["mde"].min(), 1)
    put("tbMdeSlaMax", sla_b["mde"].max(), 1)
    put("tbNSigSla", int((sla_b["p_welch_holm"] < 0.05).sum()), 0)
    # Main comparisons on testbed B, as $p\pTbMain...$ (Holm within the family).
    cmp_word = {"sla_violation_pct": "Sla", "lat_p95_all_ms": "PnfAll", "pod_seconds": "Pods",
                "failure_pct": "FailPct", "goodput_rps": "Goodput", "lat_p95_ms": "Pnf"}
    for _, r in comp.iterrows():
        short = cmp_word[r["metric"]]
        put(f"pTbMain{B_WL[r['workload']]}{short}{b_cfg(r['b'])}vs{b_cfg(r['a'])}",
            r["p_welch_holm"], 3)
    # Agreement between the testbeds per metric.
    for metric, short in cmp_word.items():
        sub = avb[avb["metric"] == metric]
        if len(sub):
            put(f"agrSame{short}", int((sub["agreement"] == "same").sum()), 0)
            put(f"agrTotal{short}", len(sub), 0)

    # Load generator on testbed B: Locust's own CPU warnings (it warns above
    # 90%) and the open-loop generator's lag behind its schedule.
    raw_b = REPO / "results" / "testbed_b" / "raw"
    warned_b, lags_b = 0, []
    for run_dir in raw_b.iterdir():
        out = run_dir / "locust_stdout.txt"
        if out.exists() and "CPU usage above" in out.read_text(encoding="utf-8", errors="replace"):
            warned_b += 1
        if "-open__" in run_dir.name:
            lags_b.append(pd.read_csv(run_dir / "requests.csv", usecols=["sched_lag_ms"])["sched_lag_ms"])
    put("tbGeneratorCpuWarnings", warned_b, 0)
    if lags_b:
        put("tbOpenLagNinetyNine", pd.concat(lags_b).quantile(0.99), 1)

    # Long runs: violation rate and failed requests in the first and second
    # half hour of each 60-minute run, to show drift.
    halves = []
    for d in sorted((REPO / "results" / "testbed_b" / "raw").glob("*__bursty-60__*")):
        # Runs 1-2 (aws_long) and runs 3-5 (r4_long, revision 4).
        if json.loads((d / "meta.json").read_text(encoding="utf-8")).get("batch") not in (
                "aws_long", "r4_long"):
            continue
        req = pd.read_csv(d / "requests.csv", usecols=["start_ts", "latency_ms", "success"])
        t = req["start_ts"] - float((d / "requests.csv.start").read_text().strip())
        viol = (req["success"] == 0) | (req["latency_ms"] > plan_b["sla_ms"])
        row = {"config": d.name.split("__")[0]}
        for half, (lo, hi) in (("first", (0, 1800)), ("second", (1800, 3600))):
            m = (t >= lo) & (t < hi)
            row[f"sla_{half}"] = 100 * viol[m].mean()
            row[f"fail_{half}"] = int((req["success"][m] == 0).sum())
        halves.append(row)
    if halves:
        hv = pd.DataFrame(halves)
        put("tbLongMaxHalfDiff", (hv["sla_second"] - hv["sla_first"]).abs().max(), 1)
        for config, g in hv.groupby("config"):
            put(f"tb{b_cfg(config)}LongFailnFirst", g["fail_first"].mean(), 1)
            put(f"tb{b_cfg(config)}LongFailnSecond", g["fail_second"].mean(), 1)

    # Supplementary comparisons: p-values (Holm within the family).
    ex = pd.read_csv(B_OUT / "comparisons_extra.csv")
    study_word = {"predictive": "Pred", "fixed8": "FixedEight", "drain": "Drain", "open": "Open",
                  "slow": "Slow", "slow-alt": "SlowAlt", "io": "Io", "mem": "Mem",
                  "predictive60": "PredSixty", "predictive90": "PredNinety"}
    for _, r in ex.iterrows():
        short = B_METRIC[r["metric"]][0]
        name = (f"pTb{study_word[r['study']]}{B_WL[r['workload']]}{short}"
                f"{b_cfg(r['a'])}vs{b_cfg(r['b'])}")
        put(name, r["p_welch_holm"], 3)
    put("tbExtraN", len(ex), 0)
    put("tbExtraNSig", int((ex["p_welch_holm"] < 0.05).sum()), 0)
    put("tbExtraNSigHolmAll", int((ex["p_welch_holm_all"] < 0.05).sum()), 0)

    # Factorial design on testbed B.
    fac = pd.read_csv(B_OUT / "factorial.csv")
    name = {"sla_violation_pct": "Sla", "pod_seconds": "Pods", "failures": "Failn",
            "lat_p95_ms": "Pnf"}
    term = {"T": "Target", "U": "Up", "D": "Down", "TU": "TargetUp", "TD": "TargetDown",
            "UD": "UpDown", "TUD": "Three"}
    digits = {"Sla": 1, "Pods": 0, "Failn": 1, "Pnf": 0}
    for _, r in fac.iterrows():
        base = f"fxb{name[r['metric']]}{term[r['term']]}"
        put(base, r["effect"], digits[name[r["metric"]]])
        put(f"{base}P", "<0.001" if r["p_holm"] < 0.001 else f"={r['p_holm']:.3f}")
    inter = fac[fac["term"].str.len() > 1]
    put("fxbNSigInteractions", int((inter["p_holm"] < 0.05).sum()), 0)
    cells = pd.read_csv(B_OUT / "factorial_cells.csv").set_index("config")
    d300 = cells[cells.index.str.endswith("d300")]["pod_seconds"].mean()
    d60 = cells[cells.index.str.endswith("d60")]["pod_seconds"].mean()
    put("fxbDownPodSavingPct", 100 * (d300 - d60) / d300, 0)
    rep = pd.read_csv(B_OUT / "factorial_replication.csv")
    put("fxbRepN", len(rep), 0)
    put("fxbRepNSig", int((rep["p_welch_holm"] < 0.05).sum()), 0)
    pods = rep[rep["metric"] == "pod_seconds"].iloc[0]
    put("fxbRepPodsDiffPct", 100 * abs(pods["mean_corner"] - pods["mean_earlier"])
        / pods["mean_earlier"], 1)


def claim_checks() -> None:
    """Revision 4: asserts for the claims the text makes in words, so that a
    change of the data that falsifies a sentence stops the build."""
    c = pd.read_csv(B_OUT / "comparisons_extra.csv")
    c = c[c["metric"] == "sla_violation_pct"]
    io = c[c["study"] == "io"]
    d = io[io["a"] == "default-io"]
    assert (io["mean_a"] > io["mean_b"]).all(), "/io: every HPA has more violations than Fixed"
    assert (io["p_welch_holm"] <= d["p_welch_holm"].iloc[0]).all(), "/io: Default has the largest p"
    mem = c[c["study"] == "mem"]
    assert (mem["mean_a"] < mem["mean_b"]).all() and (mem["p_welch_holm"] < 0.001).all(), "/mem"
    bal = mem[mem["a"] == "balanced-mem"]["p_welch_holm"].iloc[0]
    assert (mem["p_welch_holm"] <= bal).all(), "/mem: Balanced has the largest p"
    slow = c[c["study"] == "slow"]
    ds = slow[slow["a"] == "default-slow"]["p_welch_holm"].iloc[0]
    assert (slow["mean_a"] > slow["mean_b"]).all() and (slow["p_welch_holm"] <= ds).all(), "slow"
    p60 = c[c["study"] == "predictive60"]
    vs30 = p60[p60["b"] == "predictive"].set_index("workload")
    assert vs30.loc["steady", "p_welch_holm"] < 0.05 and vs30.loc["periodic", "p_welch_holm"] < 0.05
    assert vs30.loc["bursty", "p_welch_holm"] >= 0.05, "h60 bursty: not significant"
    per = p60[p60["workload"] == "periodic"]
    assert (per["mean_a"] < per["mean_b"]).all(), "h60 periodic: fewest violations of all"
    p90 = c[c["study"] == "predictive90"]
    assert (p90["p_welch_holm"] < 0.05).all() and (p90["mean_a"] < p90["mean_b"]).all(), "h90"
    cells = pd.read_csv(B_OUT / "gen_cells.csv")
    m = cells[(cells["load"] == "matched") & (cells["generator"] == "locust")
              & (cells["workload"] == "bursty")].set_index("config")
    assert m["sla_violation_pct"].idxmin() == "responsive", "matched bursty: Responsive fewest"


if __name__ == "__main__":
    main()
