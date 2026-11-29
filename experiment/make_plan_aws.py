"""Write experiment/plan_aws.json, the plan for testbed B (revision 2).

Testbed B repeats the study on a dedicated multi-node cluster in AWS. Every
setting that is not listed here is copied unchanged from plan.json (users,
workload schedules, run length, sampling, SLA, HPA manifests), so the two
testbeds differ only in the machines, the pod network and the generator
host. The extra configurations and batches answer the second review.

  python experiment/make_plan_aws.py
"""

import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
plan = json.loads((REPO / "experiment" / "plan.json").read_text(encoding="utf-8"))

WORKERS = ["10.42.1.11", "10.42.1.12", "10.42.1.13"]
MAIN = ["fixed", "default", "responsive", "balanced"]
WORK3 = ["steady", "bursty", "periodic"]

aws = {k: v for k, v in plan.items() if k not in ("revision", "revision2")}
aws["_comment"] = ("Testbed B (revision 2): kubeadm cluster of one control plane and three "
                   "worker nodes (c7i-flex.large) in AWS ap-south-1, load generator on its own "
                   "c7i-flex.large. Written by experiment/make_plan_aws.py; do not edit by hand.")
aws["testbed"] = "aws"
aws["docker_network"] = "host"
aws["target_host"] = ",".join(f"http://{ip}:30080" for ip in WORKERS)
aws["locust_cpus"] = "2"  # the whole load-generator VM; Locust itself uses one core
aws["app_image"] = "hpa-web:1.1"
aws["k8s_version"] = "1.37.0"
aws["flannel_version"] = "v0.28.11"

cfgs = {c: dict(v) for c, v in plan["configs"].items()}
for c in cfgs.values():
    c.pop("revision", None)

# Open-loop variants (fixed-open etc.) already exist in plan.json.
# Calibrated on the laptop on 29 Nov 2026 (docs/revision2.md, "Calibration"):
# a wait below the 250 ms SLA with about the per-pod capacity of /work, and the
# tested buffer size whose CPU cost per request is closest to /work's.
IO_ENV = {"IO_MS": "150", "IO_ROUNDS": "1000"}
MEM_ENV = {"MEM_MB": "8"}
MEM_RES = {"requests": "cpu=250m,memory=256Mi", "limits": "cpu=500m,memory=512Mi"}
for base in MAIN:
    cfgs[f"{base}-io"] = dict(plan["configs"][base], endpoint="/io", env=IO_ENV,
                              _comment=f"{base} serving /io: {IO_ENV['IO_MS']} ms wait per request, "
                                       "little CPU (I/O-bound service).")
    cfgs[f"{base}-mem"] = dict(plan["configs"][base], endpoint="/mem", env=MEM_ENV,
                               resources=MEM_RES,
                               _comment=f"{base} serving /mem: {MEM_ENV['MEM_MB']} MB allocated, "
                                        "touched and copied per request; memory limit 512Mi.")
    for c in (f"{base}-io", f"{base}-mem"):
        cfgs[c].pop("revision", None)
for base in ["default", "responsive", "balanced"]:
    cfgs[f"{base}-slow"] = dict(plan["configs"][base], env={"STARTUP_DELAY_S": "30"},
                                _comment=f"{base} with a slow-starting app (30 s before a new pod "
                                         "can serve).")
    cfgs[f"{base}-slow"].pop("revision", None)
cfgs["responsive-drain-slow"] = dict(plan["configs"]["responsive-drain"],
                                     env={"STARTUP_DELAY_S": "30"},
                                     _comment="responsive-drain with the slow-starting app.")
cfgs["responsive-drain-slow"].pop("revision", None)
pred = {"hpa": None, "initial_replicas": 2,
        "extra_manifests": ["k8s/predictive/predictive.yaml"],
        "scaler_script": "k8s/predictive/scaler.py"}
cfgs["predictive"] = dict(pred, _comment="Forecast-based autoscaler (k8s/predictive/scaler.py, "
                                         "Holt's linear method, 30 s horizon, 65% target) instead "
                                         "of an HPA.")
cfgs["predictive-slow"] = dict(pred, env={"STARTUP_DELAY_S": "30"},
                               _comment="predictive with the slow-starting app.")
aws["configs"] = cfgs

wl = dict(plan["workloads"])
# 60-minute runs: the bursty pattern repeated every 270 s, and the periodic wave.
bursts = [[s, s + 90] for s in range(120, 3600 - 90, 270)]
wl["bursty-60"] = {"like": "bursty", "duration_s": 3600, "bursts_s": bursts,
                   "onsets_s": [b[0] for b in bursts]}
wl["periodic-60"] = {"like": "periodic", "duration_s": 3600, "period_s": 200,
                     "onsets_s": list(range(0, 3600, 200))}
wl["trace"] = {"like": "trace", "file": "trace_600s.csv", "onsets_s": []}
aws["workloads"] = wl

aws["batches"] = {
    "aws_main": {"seed": 20261201, "blocks": [
        {"configs": MAIN, "workloads": WORK3, "reps": list(range(1, 11))}]},
    "aws_open": {"seed": 20261202, "blocks": [
        {"configs": [f"{c}-open" for c in MAIN], "workloads": WORK3, "reps": list(range(1, 6))}]},
    "aws_factorial": {"seed": 20261203, "blocks": [
        {"configs": [c for c in plan["configs"] if c.startswith("fx-")], "workloads": ["bursty"],
         "reps": list(range(1, 6))}]},
    "aws_baselines": {"seed": 20261204, "blocks": [
        {"configs": ["predictive"], "workloads": WORK3, "reps": list(range(1, 11))},
        {"configs": ["fixed8", "responsive-drain"], "workloads": WORK3, "reps": list(range(1, 6))}]},
    "aws_workloads": {"seed": 20261205, "blocks": [
        {"configs": [f"{c}-io" for c in MAIN] + [f"{c}-mem" for c in MAIN],
         "workloads": ["bursty"], "reps": [1, 2, 3]},
        {"configs": ["default-slow", "responsive-slow", "balanced-slow", "responsive-drain-slow",
                     "predictive-slow"], "workloads": ["bursty"], "reps": [1, 2, 3]}]},
    "aws_trace": {"seed": 20261206, "blocks": [
        {"configs": MAIN + ["predictive"], "workloads": ["trace"], "reps": [1, 2, 3]}]},
    "aws_long": {"seed": 20261207, "blocks": [
        {"configs": MAIN, "workloads": ["bursty-60"], "reps": [1, 2]}]},
}
for k, v in aws["batches"].items():
    v["batch"] = k
    aws[k] = v  # run_experiments.py --batch <name> reads plan[<name>]

out = REPO / "experiment" / "plan_aws.json"
out.write_text(json.dumps(aws, indent=2) + "\n", encoding="utf-8")
n = {k: sum(len(b["configs"]) * len(b["workloads"]) * len(b["reps"]) for b in v["blocks"])
     for k, v in aws["batches"].items()}
print(f"wrote {out.relative_to(REPO)}: {n}, total {sum(n.values())} runs")
