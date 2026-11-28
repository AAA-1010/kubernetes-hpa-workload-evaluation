# kubernetes-hpa-workload-evaluation

Experimental evaluation of Kubernetes Horizontal Pod Autoscaler (HPA)
configurations under steady, bursty, and periodic web workloads.

Research article: *Experimental Sensitivity Analysis of Kubernetes Horizontal
Pod Autoscaler Configurations under Steady, Bursty, and Periodic Web
Workloads*. Ali Aamir Ashraf (22I-1199), Basim Kafeel (22I-0775), Basharat
Hussain and Muhammad Islam. Ali Aamir Ashraf and Basim Kafeel are BS Computer
Science students at FAST-NUCES Islamabad (Section CS-B, Group G01).

Everything needed to reproduce the results is in this repository: the test
application, the Kubernetes manifests, the load-generator scripts, the
experiment runner, the raw measurements and the analysis code.

## What the experiment does

One CPU-bound web service runs in a local single-node Kubernetes cluster
(kind). Four scaling configurations are compared under three traffic patterns,
with five repetitions each (60 runs of 10 minutes). Repetitions 1-3 were run
first; repetitions 4-5 and four supplementary experiments were added in the
revision (see [docs/revision1.md](docs/revision1.md)):

| Configuration | Scaling | CPU target | min/max pods | Scale-up | Scale-down |
|---|---|---|---|---|---|
| Fixed | none (4 pods) | - | 4/4 | - | - |
| Default | HPA, built-in behaviour | 80% | 2/10 | max(100%, 4 pods)/15 s | 300 s window |
| Responsive | HPA, tuned for speed | 50% | 2/10 | max(200%, 4 pods)/15 s | 60 s window, 50%/15 s |
| Balanced | HPA, tuned for a middle ground | 65% | 2/10 | 2 pods/15 s, 15 s window | 120 s window, 1 pod/30 s |

Supplementary experiments (revision 1): one-factor-at-a-time variants of
Default (target 50% or 65%, 60 s scale-down window, 2-pod scale-up; bursty
workload), Responsive with graceful termination (10 s pre-stop delay, 30 s
grace period), a cost-matched fixed baseline with 8 pods, and the four main
configurations driven by an open-loop load generator (`workloads/openloop.py`).

Workloads (each Locust user sends at most one request per second):
steady (constant), bursty (two sharp 90 s bursts), periodic (raised-cosine
wave with a 200 s period). All values live in `experiment/plan.json`; the
manifests are in `k8s/`.

Per run we record every request (start time, latency, success) and, every
5 s, the replica counts, the HPA's view of CPU, and per-pod CPU and memory
from the Metrics API. Revision runs also stream every pod and EndpointSlice
change from the Kubernetes API (`experiment/watcher.py`). The analysis reports
mean, p50/p95/p99 latency (also with failures counted as the 10 s time-out),
throughput, goodput, offered load, failure rate, SLA violations at 150-500 ms,
scale-up delay, scaling actions, average/maximum pods, CPU/memory use and
pod-seconds, and compares configurations with Welch and exact permutation
tests (Holm-corrected), confidence intervals and Hedges' g.

## Repository layout

```
app/                 test web service (Flask + Gunicorn) and Dockerfile
k8s/                 kind cluster config, app Deployment/Service, HPA manifests
workloads/           Locust load generator and the workload shapes
experiment/          plan.json, cluster setup, run orchestration, sampler
analysis/            metrics, statistics, event analysis, tables, figures,
                     and paper_numbers.py (every number quoted in the text)
results/raw/         raw data of every run, one folder per run
results/processed/   per-run metrics, summary statistics, time series, failures
results/pilot/       pilot runs used to fix the design (see docs/pilot.md)
results/run_log.txt  log of the first session (run order and timing)
results/run_log_revision1.txt  log of the revision session
results/environment*.json  tool and image versions, git commit used
docs/pilot.md        what each pilot run showed and what was changed
docs/revision1.md    revision runs: plan, environment, incidents
paper/               article source (main.tex, self-contained after
                     build.py), DOI-verified bibliography, generated tables
                     and figures
```

## Requirements

- Docker (Docker Desktop on Windows/macOS), with at least 4 CPUs and 6 GB
  memory assigned
- kind and kubectl
- Python 3.10+ with `pip install -r requirements.txt`

Locust runs inside the official `locustio/locust` container on the kind
Docker network, so it does not need to be installed on the host.

## Reproducing the results

```bash
python experiment/setup_cluster.py            # cluster, Metrics Server, images
python experiment/run_experiments.py --calibrate
python analysis/calibration.py                 # one-pod capacity (pilot)
python experiment/run_experiments.py --dry-run # show the randomised run order
python experiment/run_experiments.py           # repetitions 1-3 (36 runs, about 7 hours)
python experiment/run_experiments.py --revision # repetitions 4-5 and supplementary (59 runs, about 12 hours)
python analysis/analyze.py                     # per-run metrics, summary, table
python analysis/failures.py                    # failed requests vs scale-down
python analysis/lifecycle.py                   # failed requests vs pod/endpoint events
python analysis/stats.py                       # tests, confidence intervals, tables
python analysis/paper_numbers.py               # every number quoted in the article
python analysis/plots.py                       # figures
python paper/build.py                          # copy numbers and tables into main.tex
python analysis/test_stats_util.py             # check the statistics helpers
```

The analysis scripts only read `results/raw/`, so they can be run on the
committed data without a cluster.

The runner is resumable: finished runs are skipped when it is restarted.
To repeat a single cell, for example: `python experiment/run_experiments.py
--only default:bursty --reps 1`. Remove the cluster afterwards with
`kind delete cluster --name hpa-exp`.

## Results in brief

Per-run metrics are in `results/processed/run_metrics.csv`, means and
standard deviations per configuration and workload in
`results/processed/summary.csv`, and every pairwise comparison in
`results/processed/comparisons.csv`. The article quotes no hand-typed
results: each number is a macro generated from these files by
`analysis/paper_numbers.py`.

In short, for this single-node setup:

- Every HPA configuration had fewer SLA violations than four fixed pods, but
  it also provisioned more capacity; eight fixed pods of about the same cost
  were not significantly worse.
- Among the HPA configurations, the scale-down window (not the CPU target or
  the scale-up rule) decided how much capacity was held between bursts. A
  short window caused failed requests at pod termination, which a 10 s
  pre-stop delay removed.
- The load generator matters. Locust users became synchronised (most of a
  second's requests sent within the same 100 ms), which raised latency at low
  pod load. The open-loop generator reversed the comparison under bursts: the
  HPA configurations, starting from two pods, were overloaded, their health
  checks failed, and the HPA lost its CPU metric.

`run_metrics.csv` includes the arrival synchronisation of every run
(`arrival_sync_pct`), readiness and liveness failures, liveness restarts,
the time without an HPA CPU value (`hpa_metric_unknown_s`) and the fewest
ready pods.

## Notes on method

- The namespace is deleted and re-created before every run; the run starts
  only after all pods are ready, the Metrics API reports them and (for HPA
  configurations) the HPA has read its first CPU value, followed by a 30 s
  settle period.
- Runs execute in a random order with a fixed seed to spread slow drift of
  the host across configurations (one order per session).
- Requests use `Connection: close` so that kube-proxy distributes new
  connections across all ready pods, including pods added during a run.
- Load generator and cluster share one machine; the Locust container is
  limited to one CPU. Latency sometimes grew although the pods were far below
  their CPU limits; the arrival analysis traces most of this to synchronised
  Locust users (`constant_throughput(1)` keeps each user on its own
  one-second schedule). In one run (default, periodic, rep 1) Locust warned once
  about CPU above 90%. Results describe this local setup and are not a
  statement about production clusters or multi-node deployments.

## License

MIT, see `LICENSE`.
