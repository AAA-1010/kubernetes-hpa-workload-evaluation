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
EQ3 = [f"{w}-eq" for w in WORK3]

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
aws["k6_image"] = "grafana/k6:2.4.0"  # revision 4: established open-loop generator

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
# Revision 4 (fourth review). Open-loop generator with a larger request pool
# (needed above 150 requests per second) and evenly spaced or Poisson
# arrivals; a forecast-based controller whose horizon covers the system's
# delays: metrics lag (about 30 s in the pilot) + pod start-up + one 15 s
# period, i.e. 60 s for the normal app and 90 s for the slow-starting one.
# These rules were fixed before any revision-4 run.
POOL = {"MAX_IN_FLIGHT": "3000"}
for base in MAIN:
    for arr in ("even", "poisson"):
        cfgs[f"{base}-open-{arr}"] = dict(plan["configs"][f"{base}-open"],
                                          generator_env=dict(POOL, ARRIVALS=arr),
                                          _comment=f"{base} with the open-loop generator, {arr} "
                                                   "arrivals, request pool 3000 (revision 4).")
        cfgs[f"{base}-open-{arr}"].pop("revision", None)
for base in MAIN:
    cfgs[f"{base}-k6"] = dict(plan["configs"][base], generator="k6",
                              generator_env={"MAX_VUS": "3000"},
                              _comment=f"{base} with k6 (ramping-arrival-rate) as an established "
                                       "open-loop generator (revision 4).")
    cfgs[f"{base}-k6"].pop("revision", None)
cfgs["predictive-h60"] = dict(pred, scaler_env={"HORIZON_S": "60"},
                              _comment="predictive with a 60 s horizon (revision 4).")
cfgs["predictive-slow-h90"] = dict(pred, env={"STARTUP_DELAY_S": "30"},
                                   scaler_env={"HORIZON_S": "90"},
                                   _comment="predictive-slow with a 90 s horizon (revision 4).")
# Revision 5 (co-author's review, point 2): the open-loop generator in two
# supplementary experiments, the 2x2x2 factorial design (bursty) and the
# NASA-HTTP trace, with the same settings as r4_eq_open (even arrivals,
# request pool 3000), to test whether the generator's effect holds beyond the
# main experiment. Fixed before any of these runs.
for c in [c for c in plan["configs"] if c.startswith("fx-")] + ["predictive"]:
    src = cfgs[c] if c in cfgs else plan["configs"][c]
    cfgs[f"{c}-open-even"] = dict(src, generator="openloop",
                                  generator_env=dict(POOL, ARRIVALS="even"),
                                  _comment=f"{c} with the open-loop generator, even arrivals, "
                                           "request pool 3000 (revision 5).")
    cfgs[f"{c}-open-even"].pop("revision", None)
# Revision 4: TeaStore (k8s/teastore/app.yaml) as a second application. The
# HPA scales its WebUI exactly as it scales the CPU-bound app (same manifests,
# same starting sizes); the back-end services have fixed sizes. The runner
# waits until every service is available and the home page is served.
TS = {"base": "k8s/teastore/app.yaml", "app_image": None, "endpoint": "teastore",
      "wait_all": True, "rollout_timeout_s": 600, "ready_url": "/tools.descartes.teastore.webui/",
      "warmup_workload": "warmup-ts", "warmup_cool_s": 60}
# Warm-up per starting WebUI pod (revision 4, after the full-load pilot): 30
# page actions per second per pod for 360 s, about 10,800 actions per pod,
# the amount after which one pod's cost per action had settled at 5.0 ms in
# calibration 2. Fixed starts with 4 pods, the HPA configurations with 2.
# SLA for TeaStore: about twice one warm WebUI pod's p95 at low load (92-142 ms
# at 3-6 page actions per second, calibration 1), rounded to 50 ms.
TS_SLA_MS = 200
for base in MAIN:
    n0 = plan["configs"][base]["initial_replicas"]
    cfgs[f"{base}-ts"] = dict(plan["configs"][base], **dict(TS, warmup_workload=f"warmup-ts-{n0}"),
                              sla_ms=TS_SLA_MS,
                              _comment=f"{base} scaling the TeaStore WebUI (revision 4).")
    cfgs[f"{base}-ts"].pop("revision", None)
cfgs["fixed1-ts"] = dict(TS, hpa=None, initial_replicas=1,
                         _comment="TeaStore calibration: one WebUI pod (revision 4).")
aws["configs"] = cfgs

wl = dict(plan["workloads"])
# 60-minute runs: the bursty pattern repeated every 270 s, and the periodic wave.
bursts = [[s, s + 90] for s in range(120, 3600 - 90, 270)]
wl["bursty-60"] = {"like": "bursty", "duration_s": 3600, "bursts_s": bursts,
                   "onsets_s": [b[0] for b in bursts]}
wl["periodic-60"] = {"like": "periodic", "duration_s": 3600, "period_s": 200,
                     "onsets_s": list(range(0, 3600, 200))}
wl["trace"] = {"like": "trace", "file": "trace_600s.csv", "onsets_s": []}
# Revision 4: the three main patterns at testbed A's relative load. A request
# cost 17.3 ms of CPU on testbed A and 7.7 ms on testbed B (main experiments,
# analysis/normalise.py), so every user count is multiplied by 17.3 / 7.7 =
# 2.25 and rounded: the offered load in pods' worth of requested CPU is then
# about the same as on testbed A (steady 4.7 against 4.6 pods, burst peak 8.5
# against 8.8). Fixed before any revision-4 run.
SCALE = 17.3 / 7.7
EQ_USERS = {k: int(round(v * SCALE)) for k, v in plan["users"].items()}
for w in WORK3:
    wl[f"{w}-eq"] = dict(plan["workloads"][w], like=w, users=EQ_USERS)
# TeaStore calibration (revision 4): one WebUI pod under rising load, to
# measure its capacity and CPU time per page action.
wl["calibration-ts"] = {"like": "calibration", "replicas": 1, "step_s": 60,
                        "steps_users": [3, 6, 9, 12, 15, 20, 25, 30, 40, 50]}
# Second calibration: the first (3-50 users) did not saturate the pod (about
# 230 m of its 500 m at 50 page actions per second), so higher steps.
wl["calibration2-ts"] = {"like": "calibration", "replicas": 1, "step_s": 60,
                         "steps_users": [50, 75, 100, 125, 150, 175, 200, 250]}
# TeaStore user counts (docs/revision4.md, rules written before calibration):
# one WebUI pod costs 5.0 ms of CPU per page action at its limit (calibration
# 2), so testbed A's relative load would need 17.3 / 5.0 = 3.46 times A's
# counts (peak 415 per second); the projected CPU at that peak exceeds 70% of
# the workers' 6 vCPUs, so the counts are scaled to the largest load that fits,
# a peak of 340 (factor 340 / 120), keeping A's ratios.
TS_FACTOR = 340 / 120
TS_USERS = {k: int(round(v * TS_FACTOR)) for k, v in plan["users"].items()}
for w in WORK3:
    wl[f"{w}-ts"] = dict(plan["workloads"][w], like=w, users=TS_USERS)
# Warm-up before every TeaStore run (run_experiments.py, reset_environment):
# 120 s at 10 page actions per second, not recorded.
wl["warmup-ts"] = {"like": "steady", "duration_s": 120,
                   "users": {"base": 10, "peak": 10, "steady": 10}}
for n0 in (2, 4):
    wl[f"warmup-ts-{n0}"] = {"like": "steady", "duration_s": 360,
                             "users": {"base": 30 * n0, "peak": 30 * n0, "steady": 30 * n0}}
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
    # Revision 4. A two-run pilot (not used in the article) checks that both
    # generators keep up at the higher load. The bridge repeats the main
    # experiment at the original load (runs 11-13, one per cluster when three
    # clusters share the batches with --shard) to check that the rebuilt
    # clusters behave like the first one.
    "r4_pilot": {"seed": 20261207, "blocks": [
        {"configs": ["fixed"], "workloads": ["bursty-eq"], "reps": [91]},
        {"configs": ["fixed-open-poisson"], "workloads": ["bursty-eq"], "reps": [91]},
        {"configs": ["fixed-k6"], "workloads": ["bursty-eq"], "reps": [91]}]},
    # Second pilot after the k6 fix (more pre-allocated VUs, shared schedule).
    "r4_pilot2": {"seed": 20261216, "blocks": [
        {"configs": ["fixed-k6"], "workloads": ["bursty-eq"], "reps": [92]}]},
    "r4_bridge": {"seed": 20261208, "blocks": [
        {"configs": MAIN, "workloads": WORK3, "reps": [11, 12, 13]}]},
    "r4_eq": {"seed": 20261209, "blocks": [
        {"configs": MAIN, "workloads": EQ3, "reps": list(range(1, 11))}]},
    "r4_eq_open": {"seed": 20261210, "blocks": [
        {"configs": [f"{c}-open-even" for c in MAIN] + [f"{c}-open-poisson" for c in MAIN],
         "workloads": EQ3, "reps": list(range(1, 6))}]},
    "r4_k6": {"seed": 20261215, "blocks": [
        {"configs": [f"{c}-k6" for c in MAIN], "workloads": EQ3 + WORK3,
         "reps": list(range(1, 6))}]},
    "r4_poisson": {"seed": 20261211, "blocks": [
        {"configs": [f"{c}-open-poisson" for c in MAIN], "workloads": WORK3,
         "reps": list(range(1, 6))}]},
    "r4_explore": {"seed": 20261212, "blocks": [
        {"configs": [f"{c}-io" for c in MAIN] + [f"{c}-mem" for c in MAIN],
         "workloads": ["bursty"], "reps": list(range(4, 11))},
        {"configs": ["default-slow", "responsive-slow", "balanced-slow", "responsive-drain-slow",
                     "predictive-slow"], "workloads": ["bursty"], "reps": list(range(4, 11))},
        {"configs": MAIN + ["predictive"], "workloads": ["trace"], "reps": list(range(4, 11))}]},
    "r4_predictive": {"seed": 20261213, "blocks": [
        {"configs": ["predictive-h60"], "workloads": WORK3, "reps": list(range(1, 11))},
        {"configs": ["predictive-slow-h90"], "workloads": ["bursty"], "reps": list(range(1, 11))}]},
    "r4_long": {"seed": 20261214, "blocks": [
        {"configs": MAIN, "workloads": ["bursty-60"], "reps": [3, 4, 5]}]},
    # TeaStore calibration pilot (not used for comparisons; sets the TeaStore
    # user counts, docs/revision4.md).
    "r4_ts_cal": {"seed": 20261217, "blocks": [
        {"configs": ["fixed1-ts"], "workloads": ["calibration-ts"], "reps": [1, 2]}]},
    "r4_ts_cal2": {"seed": 20261220, "blocks": [
        {"configs": ["fixed1-ts"], "workloads": ["calibration2-ts"], "reps": [1, 2]}]},
    # TeaStore: one full-load pilot (not used in the article) to check the
    # back-end services and the load generator at the peak, then the main
    # experiment in two halves of five runs each.
    "r4_ts_pilot": {"seed": 20261221, "blocks": [
        {"configs": ["default-ts"], "workloads": ["bursty-ts"], "reps": [91]}]},
    # Second pilot after the fixes (longer warm-up per pod, random start step).
    "r4_ts_pilot2": {"seed": 20261224, "blocks": [
        {"configs": ["default-ts", "fixed-ts"], "workloads": ["bursty-ts"], "reps": [92]}]},
    "r4_ts": {"seed": 20261222, "blocks": [
        {"configs": [f"{c}-ts" for c in MAIN], "workloads": [f"{w}-ts" for w in WORK3],
         "reps": list(range(1, 6))}]},
    "r4_ts2": {"seed": 20261223, "blocks": [
        {"configs": [f"{c}-ts" for c in MAIN], "workloads": [f"{w}-ts" for w in WORK3],
         "reps": list(range(6, 11))}]},
    # Equivalence tests (analysis/equivalence.py): ten runs each of eight fixed
    # pods and of the pre-stop delay (five existed), and eight fixed pods at
    # testbed A's relative load.
    "r4_equiv": {"seed": 20261218, "blocks": [
        {"configs": ["fixed8", "responsive-drain"], "workloads": WORK3, "reps": list(range(6, 11))},
        {"configs": ["fixed8"], "workloads": EQ3, "reps": list(range(1, 11))}]},
    # The main experiment on the cluster with Kubernetes v1.35.11 (cluster b5).
    # Runs 101-110, so that their names differ from those of aws_main.
    "r4_k8s135": {"seed": 20261219, "blocks": [
        {"configs": MAIN, "workloads": WORK3, "reps": list(range(101, 111))}]},
    # Revision 5: the open-loop generator in the trace and factorial
    # experiments (cluster b6). The closed-loop counterparts are aws_trace +
    # r4_explore (trace, runs 1-10) and aws_factorial (runs 1-5).
    "r5_open_trace": {"seed": 20261224, "blocks": [
        {"configs": [f"{c}-open-even" for c in MAIN + ["predictive"]], "workloads": ["trace"],
         "reps": list(range(1, 11))}]},
    "r5_open_factorial": {"seed": 20261225, "blocks": [
        {"configs": [f"{c}-open-even" for c in plan["configs"] if c.startswith("fx-")],
         "workloads": ["bursty"], "reps": list(range(1, 6))}]},
}
for k, v in aws["batches"].items():
    v["batch"] = k
    aws[k] = v  # run_experiments.py --batch <name> reads plan[<name>]

out = REPO / "experiment" / "plan_aws.json"
out.write_text(json.dumps(aws, indent=2) + "\n", encoding="utf-8")
n = {k: sum(len(b["configs"]) * len(b["workloads"]) * len(b["reps"]) for b in v["blocks"])
     for k, v in aws["batches"].items()}
print(f"wrote {out.relative_to(REPO)}: {n}, total {sum(n.values())} runs")
