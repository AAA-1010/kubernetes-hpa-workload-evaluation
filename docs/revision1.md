# Revision 1: additional runs and analysis

This note records what was added after the first review of the article
(recommendation: major revision), how the additional runs were made, and
everything that went differently from the plan. The article itself
(`paper/main.tex`) describes the design; this file is the lab notebook.

## Reviewer points and what changed

| Reviewer point | Change |
|---|---|
| Limited novelty | Contributions restated (empirical and methodological); new one-factor-at-a-time study, event-level failure analysis, graceful-termination experiment, robustness checks |
| Confounded configurations | Four one-factor-at-a-time variants of Default (`k8s/hpa/ofat-*.yaml`), bursty workload, 3 runs each |
| Fixed baseline too small | Rationale for four pods stated; cost-matched `fixed8` baseline (8 pods), 3 workloads, 2 runs each |
| Only three repetitions, no tests | Repetitions 4 and 5 of all 12 main cells; Welch t-test with 95% CI, exact permutation test, Hedges' g, Holm correction (`analysis/stats.py`, `analysis/stats_util.py`) |
| Single laptop | Stated as a limitation; the open-loop check, the Default second-burst analysis and the arrival analysis show where the setup limits results. No second machine was available |
| Closed-loop generator | Open-loop generator `workloads/openloop.py`; 4 main configurations, bursty, 2 runs each; offered load reported for all runs; arrival synchronisation (`arrival_sync_pct`) computed for every run, which showed that Locust users were synchronised |
| Failure attribution | Pod and EndpointSlice watchers (`experiment/watcher.py`) and namespace events in every revision run; `analysis/lifecycle.py`; `responsive-drain` configuration (10 s pre-stop, 30 s grace), 3 workloads, 3 runs each |
| Generalisability | Conclusions restricted to the setup; scope stated in the threats to validity |
| SLA threshold | Violation rates at 150, 200, 300, 400, 500 ms (`paper/tables/sla_sensitivity.tex`) |
| Latency of successful requests only | Failure-inclusive p95/p99 (failures counted as the 10 s time-out), goodput, offered load |
| Reproducibility and consistency | Every number in the text is a macro computed by `analysis/paper_numbers.py`; `paper/build.py` copies the generated tables and numbers into `main.tex`, so the source compiles on its own |

## The plan

`experiment/plan.json`, key `revision`: five blocks, shuffled together with
seed 20261128, executed with

```bash
python experiment/run_experiments.py --revision
```

| Block | Configurations | Workloads | Repetitions | Runs |
|---|---|---|---|---|
| Main, more repetitions | fixed, default, responsive, balanced | all three | 4, 5 | 24 |
| Graceful termination | responsive-drain | all three | 1-3 | 9 |
| One factor at a time | ofat-target50, ofat-target65, ofat-down60, ofat-up2 | bursty | 1-3 | 12 |
| Cost-matched baseline | fixed8 | all three | 1, 2 | 6 |
| Open-loop generator | fixed-open, default-open, responsive-open, balanced-open | bursty | 1, 2 | 8 |
| **Total** | | | | **59** |

Every revision run also writes `pods_watch.jsonl`, `endpoints_watch.jsonl`
and `events.json`, and its `meta.json` records `batch: revision1`, the
generator and the base manifest.

## Environment of the second session

The first three repetitions ran on 16-17 November 2026, the revision runs on
28 November 2026, on the same laptop. etcd keeps its data in memory
(`k8s/kind-config.yaml`), so the cluster did not survive the Docker restart
in between and was re-created with

```bash
python experiment/setup_cluster.py --reuse-images --env-name environment_revision1.json
```

which builds the cluster with the same pinned node image and loads the
already built application image (same image digest as in the first session)
and the same Locust image. `results/environment_revision1.json` differs from
`results/environment.json` only in the Windows build (26200 to 26300), small
differences in reported memory, and the git commit.

## Incidents

1. **Docker Desktop did not start** (28 Nov, before any run). Docker Desktop
   4.50.0 failed first in its inference component and then in its secrets
   engine, because stale Unix-socket files left in
   `%LOCALAPPDATA%\Docker\run` and `%LOCALAPPDATA%\docker-secrets-engine`
   could not be removed. The Docker processes were stopped and the two
   folders renamed (suffix `.stale-20261128`); Docker then started normally.
   No experiment data were involved.
2. **Cluster lost.** After the Docker restart, `kubectl` returned
   `Forbidden` because the in-memory etcd data were gone. The cluster was
   deleted and re-created as above.
3. **Runner restarted after its first run.** The first invocation (01:37)
   used a plan of 45 runs, before the cost-matched and open-loop blocks were
   added. It completed `balanced__bursty__r5` and was stopped at 01:48,
   while it was resetting the environment for its second run (no data were
   recorded for that run). The runner was restarted at 01:49 with the full
   plan of 59 runs in a new random order (same seed); it skips finished
   runs, so `balanced__bursty__r5` was kept. Both invocations are in
   `results/run_log_revision1.txt`.
4. **Other activity on the laptop.** While the runs were in progress the
   laptop also ran the monitoring of the runner and, at Idle process
   priority, parts of the analysis scripts. The article states this under
   internal validity.

All 59 runs finished at 12:47 on 28 November 2026; none failed the validity
checks.

Runs that fail the validity checks (mains power, sampling gaps, control-plane
restarts) are moved to `results/invalid/` and repeated automatically; the
article reports their number.

## Reproducing the revision analysis

```bash
python analysis/analyze.py          # per-run metrics (all runs)
python analysis/failures.py         # failures vs scale-down decisions
python analysis/lifecycle.py        # failures vs pod and endpoint events
python analysis/stats.py            # comparisons and supplementary tables
python analysis/paper_numbers.py    # every number quoted in the text
python analysis/plots.py            # figures
python paper/build.py               # copy numbers and tables into main.tex
python analysis/test_stats_util.py  # check the statistics helpers
```
