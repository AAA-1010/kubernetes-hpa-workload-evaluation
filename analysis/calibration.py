"""Summarise the pilot (calibration) run: one fixed pod under step-wise load.

For every load step it reports throughput, latency and the pod's CPU use,
which shows the request rate one pod can sustain. That capacity is used to
choose the user counts and SLA threshold in experiment/plan.json.

Usage:  python analysis/calibration.py [RUN_DIR [OUT_CSV]]
        (revision 2: other calibration runs, e.g. of the /mem and /io endpoints)
Output: results/processed/calibration.csv (+ printed table)
"""

import json
import os
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
RUN = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "results" / "raw" / "fixed__calibration__r1"


def main() -> None:
    # Revision 4: the plan (HPA_PLAN, e.g. experiment/plan_aws.json) and the
    # run's own calibration workload (e.g. calibration-ts for TeaStore).
    plan = json.loads((REPO / os.environ.get("HPA_PLAN", "experiment/plan.json"))
                      .read_text(encoding="utf-8"))
    meta = json.loads((RUN / "meta.json").read_text(encoding="utf-8"))
    spec = plan["workloads"][meta.get("workload", "calibration")]
    t0 = float((RUN / "requests.csv.start").read_text().strip())
    req = pd.read_csv(RUN / "requests.csv")
    req["t"] = req["start_ts"] - t0
    cl = pd.read_csv(RUN / "cluster.csv")
    cl["t"] = cl["ts"] - (t0 - meta["docker_minus_host_s"])

    rows = []
    step = spec["step_s"]
    warmup = 15  # ignore the first seconds of each step while users ramp
    for i, users in enumerate(spec["steps_users"]):
        a, b = i * step + warmup, (i + 1) * step
        r = req[(req["t"] >= a) & (req["t"] < b)]
        ok = r[r["success"] == 1]
        c = cl[(cl["t"] >= a) & (cl["t"] < b)]
        rows.append({
            "target_users": users,
            "throughput_rps": len(ok) / (b - a),
            "failure_pct": 100.0 * (len(r) - len(ok)) / len(r) if len(r) else float("nan"),
            "mean_ms": ok["latency_ms"].mean(),
            "p50_ms": ok["latency_ms"].quantile(0.5),
            "p95_ms": ok["latency_ms"].quantile(0.95),
            "pod_cpu_m": pd.to_numeric(c["cpu_m_total"], errors="coerce").mean(),
            # Revision 4: CPU of the other services (TeaStore back-ends), if recorded.
            "other_cpu_m": (pd.to_numeric(c["cpu_m_other"], errors="coerce").mean()
                            if "cpu_m_other" in c else float("nan")),
        })
    out = pd.DataFrame(rows)
    out["cpu_ms_per_req"] = out["pod_cpu_m"] / out["throughput_rps"]
    path = Path(sys.argv[2]) if len(sys.argv) > 2 else REPO / "results" / "processed" / "calibration.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False)
    print(out.round(1).to_string(index=False))


if __name__ == "__main__":
    main()
