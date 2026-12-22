# Revision 4: lab notebook

Fourth review (received 6 December 2026, major revision): the article was
judged satisfactory, with six major and five minor comments. The text-only
answers are in `paper/response_R4.tex` (commit 7047570). After discussing
them, the supervisor asked for additional experiments wherever they could
strengthen the answers rather than qualify them. This file records what was
run, how, and everything that went differently from the plan.

## What the new runs answer

| Comment | Weakness in the text-only answer | New runs (batch in `experiment/plan_aws.json`) |
|---|---|---|
| Major 1, cross-testbed comparability | Testbed B ran at about 44% of testbed A's relative load, so environment and load could not be separated | `r4_eq`: main experiment on testbed B with every user count multiplied by 17.3/7.7 = 2.25 (steady 157, base 45, peak 270), so the offered load in pods' worth of CPU matches testbed A; `r4_bridge`: runs 11-12 of the original main experiment on the rebuilt cluster |
| Major 3, generator | Finding limited to Locust and our own generator with evenly spaced arrivals, which was not validated | `r4_eq_open`: our generator with even and with Poisson arrivals at the matched load; `r4_k6`: k6 2.4.0 (ramping-arrival-rate) with the same schedule at both loads; `r4_poisson`: Poisson arrivals at the original load |
| Major 2, exploratory batches | Three runs or fewer | `r4_explore`: runs 4-10 of the I/O-bound, memory-bound, slow-start and trace experiments; `r4_long`: runs 3-5 of the 60-minute runs |
| Major 4, forecast controller | 30 s horizon shorter than the system's delays | `r4_predictive`: horizon 60 s (normal app) and 90 s (slow-starting app), from the rule metrics lag (about 30 s) + pod start-up + one 15 s period, fixed before any run |
| Major 5, external validity | One CPU-bound application, one Kubernetes version | TeaStore 1.4.2 (a multi-tier Java microservice application) on its own cluster, the HPA scaling its WebUI (`r4_ts_cal`, then the TeaStore main batch); the main experiment on a cluster with Kubernetes v1.35.11 (the oldest release still supported, one year older than v1.37.0) |
| Own addition: "not worse" statements | A non-significant difference is not evidence of no difference | `analysis/equivalence.py`: equivalence and non-inferiority tests (Welch TOST) with margins fixed before analysis; `r4_equiv`: runs 6-10 of eight fixed pods and of the pre-stop delay, and eight fixed pods at the matched load |

All design choices above (the scale factor, the horizons, the run counts and
the seeds) were written into `experiment/make_plan_aws.py` before the first
revision-4 run (commits 5e3f1ab and 3c81d1a).

## Code changes

- `workloads/shapes.py`: a workload may set its own `users` (used by the
  `-eq` workloads); every earlier workload is unchanged.
- `workloads/openloop.py`: `ARRIVALS=even|poisson` (default `even`, the
  earlier behaviour), `ARRIVAL_SEED`, `MAX_IN_FLIGHT` (default 1500 as
  before; 3000 for the new configurations, since 270 requests per second
  times the 10 s timeout exceeds 1500). Poisson gaps restart at every second,
  which is exact for a rate that is constant within each second. Local check:
  2,000 simulated seconds at 120 per second gave mean 119.9 and variance 121.1.
- `workloads/k6_openloop.js` and `experiment/run_experiments.py`: k6 as a
  third generator. The runner writes the per-second schedule from
  `shapes.py` to `schedule.json`; k6 logs one line per request (start time,
  wall-clock latency including connection set-up, status, error code), which
  the runner turns into the usual `requests.csv`. Each run's generator and
  scaler settings are stored in `run_meta.json`.
- `experiment/make_plan_aws.py`: new workloads, configurations and batches;
  every earlier batch, configuration and workload is unchanged (checked by
  comparing the regenerated `plan_aws.json` with the previous one).

## Testbed B, rebuilt (6 December 2026)

- 23:0x-23:24 (PKT): `testbed.py keys/apply/bootstrap --ref 5e3f1ab`; four nodes
  Ready, Kubernetes v1.37.0, containerd 2.4.2, Flannel v0.28.11, Metrics
  Server v0.7.2. Environment in `results/testbed_b/environment_r4.json`
  (bootstrap writes `environment.json`; the first cluster's record was
  restored from git and the new one saved under its own name).
- Differences from the first cluster: Ubuntu image of 5 December instead of
  20 November 2026 (kernel 7.0.0-1021-aws instead of 1018). `hpa-web:1.0` has
  the same digest; `hpa-web:1.1` was rebuilt from the same files (`app/` and
  `k8s/` are identical between the two build commits), so only its image ID
  differs. The bridge runs check whether these differences matter.
- k6 image pulled on the load VM: `grafana/k6:2.4.0`,
  `sha256:d41bb79cd8de5a7ad619b53570e3712633e8bff0937010a5c6c57a4747e7a276`
  (k6 v2.4.0, go1.27.3).
- 23:24: `r4_pilot` queued at 3c81d1a (three runs at the matched bursty load:
  Locust, our generator with Poisson arrivals, k6). The pilot checks that
  each generator keeps up at 270 requests per second; its runs are not used
  in the article.

## Pilots (7 December 2026, not used in the article)

- `r4_pilot` (runs 91, bursty at the matched load, 270 users at the peak):
  Locust kept the base rate exactly (45 per second) but reached only about
  230 requests per second in the bursts, because a closed-loop user waits for
  its answer and four fixed pods were overloaded; no Locust CPU warning, no
  failed request. Our generator with Poisson arrivals sent 66,943 requests,
  none delayed by the request pool; 4,676 failed (overload of four pods).
  k6 dropped 1,579 of its scheduled iterations (2.4%) with 400 pre-allocated
  VUs.
- Fix (commit bb265e4): 2,200 pre-allocated VUs and the schedule shared
  between VUs (SharedArray). `r4_pilot2` (fixed-k6, run 92): 67,499 of 67,500
  scheduled requests sent, none dropped. k6's memory use was not measured in
  the pilot (the sampling command failed); it is checked during `r4_k6`.

## Several clusters in parallel (7 December 2026)

- Commit f2c6142: further clusters run in their own Terraform workspace (b2,
  b3, ...; same private addresses, own VPC), and `--shard i/n` gives cluster i
  the repetitions r with r mod n = i. Every configuration and workload is
  therefore run on every cluster, and the cluster is stored with each run
  (`run_meta.json`, field `cluster`), so it can be checked as a covariate.
  Bridge runs 11-13 give each cluster one run of the original main
  experiment.
- Clusters default (shard 0/3), b2 (1/3) and b3 (2/3) run the revision-4
  batches; each queue lists them twice, so the second pass fills in any run
  that failed. `infra/aws/watchdog.sh` (cron, every 10 minutes) restarts a
  queue that stopped before writing "queue finished"; `infra/aws/status_all.py`
  reports every cluster. A scheduled check runs it every 6 hours and appends
  to `results/testbed_b/checks_r4.log`.
- 00:22-00:23 PKT: the three queues were replaced by queues that also contain
  `r4_equiv` (after `r4_eq`), at commit d031e21. The old queue scripts were
  stopped; the runner of `r4_bridge` already running was left alone, and the
  new queues wait for it. The commit file of each batch now gains one
  timestamped line per start instead of being overwritten, so the commit of
  every run stays traceable (the first line of `commit_r4_bridge.txt` is the
  earlier commit 8e6d48f).

## TeaStore (cluster b4)

- Application: TeaStore 1.4.2 (Descartes Research), images
  `descartesresearch/teastore-*:1.4.2`, manifest `k8s/teastore/app.yaml`
  based on the project's `teastore-ribbon.yaml` (pod IPs registered with the
  registry). The WebUI is the Deployment `web` (label app=web, NodePort
  30080) with the CPU-bound app's request and limit (250m, 500m) and is the
  only part the HPA scales, with the same HPA manifests and starting sizes;
  the back-end services have fixed sizes (database 1, registry 1,
  persistence 1, auth 2, image 2, recommender 1) and limits of one core.
- Load: TeaStore's own Locust example (home, login, 1-4 times category,
  product and add-to-cart, buy with probability one half, profile, logout),
  sent as one page action per user per second, so users remain requests per
  second; a visit has 13.0 actions on average. A user keeps one worker
  node's address because TeaStore keeps its session in a cookie.
- Machines: m7i-flex.large (2 vCPUs, 8 GiB) instead of c7i-flex.large
  (4 GiB), because eight Java services plus up to ten WebUI pods need about
  9 GiB of memory requests.
- Collector and watchers now count only pods labelled app=web (for the
  CPU-bound app that is every pod, so nothing changes there); the back-end
  services' CPU and memory are recorded separately (`cpu_m_other`,
  `mem_mib_other`).
- Calibration (`r4_ts_cal`): one WebUI pod, 3 to 50 users in 60 s steps, to
  measure its capacity and CPU time per page action. The TeaStore user counts
  are then set with the same rule as the matched load (steady, base and peak
  in pods' worth of requested CPU as on testbed A) and written into the plan
  before the TeaStore main batch starts.

## Second Kubernetes version (cluster b5)

- Kubernetes v1.35.11 (`HPA_K8S_VERSION`), otherwise identical to the other
  clusters (c7i-flex.large, Flannel v0.28.11, Metrics Server v0.7.2). It
  checks whether the main results hold on a second release; differences in
  the HPA controller between the two releases still need to be checked in
  the release notes before the article says anything about them.

## Equivalence tests

- `analysis/equivalence.py` (commit 377c072, margins committed before the
  script was first run): violations +-2 percentage points, p95 +-25 ms (10%
  of the SLA), failed requests +-0.1 percentage points, pod-seconds +-10% and
  goodput +-2% of the reference configuration. "Not worse" statements use the
  one-sided non-inferiority test, "no change" statements both sides; Holm
  within each statement. Statements about revision-4 runs (rebuilt clusters,
  k6, eight fixed pods at the matched load) were added in fd9f41d, before
  any of those runs was analysed.
- First result on the existing runs: eight fixed pods not worse than the HPA
  in 18 of 18 tests on testbed B but only 2 of 18 on testbed A (two runs per
  group there, too few to show anything); pre-stop delay without change in
  2 of 6 tests on testbed B; the open-loop result in 25 of 27. `r4_equiv`
  adds runs where the existing ones are too few.

## TeaStore: first test on cluster b4 (7 December 2026, 00:25-00:45 PKT)

- Bootstrap of b4 at d960519 with the seven TeaStore images pulled onto every
  worker (digests in `environment_b4.json`). All services available 30 s
  after `kubectl apply`, home page served after 47 s.
- Right after start the first page views took 1.8-12 s and the image service
  used up to one core (image generation; done after about a minute). Once
  warm, pages took 20-440 ms. Hence the warm-up before every TeaStore run
  (`warmup-ts`: 120 s at 10 page actions per second, not recorded, then 60 s
  without load before the HPA is attached).
- With two persistence instances both started generating the empty database
  and one failed; its Tomcat port stayed open, so the TCP readiness check
  passed although the instance never registered. Fixed: one persistence
  instance (it used at most 60 millicores), ready only when
  `rest/generatedb/finished` answers 200.

## TeaStore: rules for SLA and user counts (written before the calibration result)

The same rules as for the CPU-bound app (docs/pilot.md, pilot v5) and the
matched load:

- **CPU time per page action** c: the WebUI pod's mean CPU divided by its
  successful page actions per second, over the calibration steps below the
  pod's 500 m limit (mean of the two calibration runs).
- **User counts:** testbed A's counts (base 20, steady 70, peak 120) times
  17.3 / c, rounded, so that the WebUI demand in pods' worth of requested
  CPU is the same as on testbed A (steady about 4.6 pods, burst peak about
  8.8), exactly as for the `-eq` workloads.
- **SLA threshold:** about twice the p95 of one warm pod at low load (the
  lowest calibration steps), rounded to 50 ms, as 250 ms was about twice the
  CPU-bound app's unloaded p95 of 110-120 ms.
- **Check:** at the peak count the back-end services' CPU, extrapolated
  linearly from the calibration, must stay well below their limits;
  otherwise their sizes are raised before the main TeaStore batch and the
  calibration is repeated.

## TeaStore calibration 1 (7 December 2026, 00:33-01:04 PKT)

- `r4_ts_cal` at edefbd3, two runs, both valid (no sampling gap, no
  control-plane restart, no failed page action). Tables in
  `results/testbed_b/processed/calibration_ts_r{1,2}.csv`.
- One WebUI pod was **not** saturated: at 50 page actions per second it used
  about 230 m of its 500 m limit, with p95 of 39-70 ms. The pod uses about
  85-110 m at 3 actions per second (background work of the JVM and the
  services), so the cost per action falls with the rate (28-38 ms at 3 per
  second, 4.6-4.7 ms at 50); the marginal cost is about 3 ms.
- The back-end services together used 220-240 m at 3 per second and about
  430 m at 50 per second (about 4.5 ms per action, more than the WebUI).
- p95 at the lowest steps (3-6 users): 92-142 ms.
- The rules above need the cost near the pod's limit, so a second
  calibration (`r4_ts_cal2`, 50-250 users) runs with the back-end services'
  CPU sampled per pod every 10 s (`kubectl top`, file
  `results/testbed_b/ts_cal2_top.txt`, pilot only).

## TeaStore: rule if testbed A's relative load does not fit (written before calibration 2)

At about 4 ms per action, testbed A's relative load would mean about 500
page actions per second at the burst peak, with the back-end services
needing more CPU than the WebUI. If the projected CPU at the peak (WebUI at
the HPA's maximum of 10 pods plus the back-end services, extrapolated from
calibration 2) exceeds 70% of the three workers' 6 vCPUs, or the load VM
cannot send the peak rate without Locust CPU warnings, then all three user
counts are scaled down by the same factor to the largest load that fits, so
the base, steady and peak keep testbed A's ratios (20:70:120). The relative
load is then reported in pods' worth of requested CPU, as for testbed B's
original runs, and the WebUI's CPU request stays 250 m so that the HPA
targets keep their meaning.

## Lost hour on cluster b4 (7 December 2026, 01:06-02:07 PKT)

- The queue for `r4_ts_cal2` at 1489a95 stopped at its `git checkout`: that
  commit added calibration 1's run files, which the load VM already held as
  untracked files, and git refuses to overwrite untracked files. The
  watchdog restarted the queue every 10 minutes and it failed the same way
  each time; no run started and no data was lost.
- Fix (7e7ae6d): the queue retries the checkout with `-f`, which replaces
  those files by the committed copies of the same runs (and resets the VM's
  copy of `environment.json`, which nothing on the VM reads). `r4_ts_cal2`
  started at 02:07 PKT. The per-pod CPU sample is in
  `/home/ubuntu/ts_cal2_top.txt` on the b4 load VM.

## TeaStore calibration 2 and the resulting settings (7 December 2026, 02:07-02:35 PKT)

- `r4_ts_cal2` (50-250 users), both runs valid. One WebUI pod saturates at
  about 100 page actions per second (97-102 at 100-250 users) with its CPU
  at the 500 m limit: **5.0 ms per page action** (4.9-5.1 in all twelve
  saturated steps). At 50 and 75 users, right after the warm-up, the cost was
  higher (6.5-8.3 ms) and the image service still busier, so the steps at
  the limit are used, as the rules require. Tables:
  `results/testbed_b/processed/calibration2_ts_r{1,2}.csv`; per-pod CPU
  every 10 s: `results/testbed_b/clusters/b4/ts_cal2_top.txt`.
- Back-end services at about 100 actions per second (per-pod sample):
  persistence 240-265 m (one pod), auth 130-180 m (two pods), image 165-190 m
  (two), recommender 35-115 m, registry and database below 20 m. Counted
  conservatively (whole CPU per action, idle included): 6.5 ms per action.
- **Load:** testbed A's relative load would be 17.3 / 5.0 = 3.46 times A's
  user counts, a peak of 415 actions per second. Projected CPU at that peak:
  WebUI 2.1 cores + back-ends 2.7 + about 0.3 for the system = 5.1 cores,
  more than 70% of 6 vCPUs (4.2). By the rule fixed before calibration 2 the
  counts are scaled to the largest load that fits, (4.2 - 0.3) / (5.0 + 6.5)
  ms = 340 per second at the peak: factor 340/120, **base 57, steady 198,
  peak 340** (82% of testbed A's relative load: steady about 3.8 and burst
  peak about 7.2 pods' worth of requested CPU, against 4.6 and 8.8).
- **Back-end sizes:** at 340 per second the persistence instance would need
  about 0.85 core, close to its 1-core limit, so its limit is raised to 2
  cores (request unchanged); the other services stay below half their limits.
- **SLA:** p95 of one warm pod at 3-6 users was 92-142 ms (mean about 111),
  twice that is about 220 ms, rounded to 50 ms: **200 ms**.
- **Deviation from the rule:** the rule said to repeat the calibration after
  raising a back-end size. A one-pod calibration cannot load the back-ends or
  the load generator at the peak (it stops at about 100 per second), so a
  full-load pilot replaces it: `r4_ts_pilot` (Default HPA, bursty, run 91,
  not used in the article) checks the back-ends' CPU against their limits
  and Locust's CPU warnings at 340 users. The main batches `r4_ts` (runs 1-5)
  and `r4_ts2` (runs 6-10) follow it in the queue and are stopped if the
  pilot shows a problem.

## TeaStore full-load pilot and two fixes (7 December 2026, 02:38-03:10 PKT)

- `r4_ts_pilot` (Default, bursty at 57/340 users, run 91): Locust kept up
  (no CPU warning, 239 actions per second in the second burst, closed loop)
  and the back-end services stayed far below their limits at the peak (each
  service at most 0.52 core, persistence 0.52 of its 2 cores; per-pod sample
  `results/testbed_b/clusters/b4/ts_pilot_top.txt`).
- Two problems of my own setup, not of TeaStore:
  1. **Warm-up too short.** At the base load (57 per second) the two warmed
     pods used about 14 ms of CPU per action instead of 5.0 and were already
     above the SLA (p50 300-430 ms); 120 s at 10 per second (about 600
     actions per pod) did not warm the JVM. In calibration 2 the cost settled
     at 5.0 ms only after several thousand actions.
  2. **Visits in step.** All users started their visit at its first page
     together, so they logged in, browsed and logged out in step for the
     whole run, a periodic mix that real visitors do not have.
- What stays as it is, because it is TeaStore's real behaviour: pods added by
  the HPA start with a cold JVM; they became Ready about 25 s after creation
  and then served slowly, and requests to them timed out (10 s) until they
  warmed up (t = 50-90 s in the pilot).
- Fixes (this commit): every user joins its first visit at a random step;
  the warm-up is 360 s at 30 actions per second per starting pod (about
  10,800 per pod: 60 users for the HPA configurations with 2 pods, 120 for
  Fixed with 4), then 60 s without load before the HPA is attached.
- The main batch `r4_ts` had started its first run with the old settings; the
  queue was stopped by hand and that unfinished run moved to
  `results/testbed_b/superseded/` on the VM (not analysed). Second pilot
  `r4_ts_pilot2` (Default and Fixed, bursty, run 92), then `r4_ts` and
  `r4_ts2`; the queue is stopped again if the pilot shows a problem.

## TeaStore second pilot (7 December 2026, 03:00-03:37 PKT)

- `r4_ts_pilot2` (bursty, run 92), both runs valid, no Locust CPU warning.
- Fixed (4 pods): 84,000 page actions, none failed; base phase p50 108 ms,
  p95 197 ms; bursts served at 325-334 per second (closed loop), p95 about
  1.0-1.3 s; after the bursts p50 12-13 ms and p95 26-57 ms. The pods were
  therefore still not fully warm at the start (TeaStore also fills its image
  and persistence caches as products are viewed); the warm-up is the same
  for every configuration, and the run starts from the same state each time.
- Default: at the base load two pods are close to the 80% target, so the HPA
  added pods; each new pod starts a cold JVM, is Ready after about 25 s and
  then times out many requests (10 s) for about a minute (1,811 failed page
  actions in the run, throughput down to 35 per second in the base phase).
  After the bursts, with ten warm pods, p50 was 15 ms.
- The setup works as designed (load generator, back-end headroom, warm-up,
  visit mix), so the main batches continue (`r4_ts` started 03:37 PKT).
- For the article: the failed requests at scale-out are TeaStore's own
  behaviour under these settings, not an error of the testbed, but they
  depend on the WebUI's CPU limit (500 m, chosen equal to the CPU-bound app
  so that the HPA settings mean the same); a JVM with a higher limit would
  warm up faster. This must be stated with the TeaStore results.


### Cluster 5: Kubernetes v1.35.11 (7 December)

- The fifth cluster could not be created on 6 December: AWS allows five VPCs
  per region by default, and the default VPC plus clusters 1-4 used them.
  The account's limit for ap-south-1 was raised to 10 (request approved
  within minutes, 7 December 09:14 UTC); nothing else about the account
  changed.
- `TF_WORKSPACE=b5 HPA_K8S_VERSION=1.35.11 testbed.py apply`: five
  c7i-flex.large machines, as clusters 1-3.
- The first bootstrap (at 5e9e67d) stopped before kubeadm was installed:
  `node.sh` looked up the package version with
  `apt-cache madison | awk '... {print; exit}'`; for v1.35.11, the first line
  listed, awk exited early, apt-cache died of SIGPIPE and `pipefail` ended the
  script. With v1.37.0 the version happened to be the last line, so the bug
  never showed. Fixed in 87cdfc3 (awk reads to the end); bootstrap repeated.

## Revision 5: co-author's review (7 December)

A co-author (F. Aadil) reviewed the revision-4 draft and made five points:
(1) make the load generator's effect the central contribution (title,
abstract, first contribution); (2) use the open-loop generator in at least
one supplementary experiment, so that its effect is not shown for the main
experiment only; (3) a power analysis table (minimum detectable effect, runs
needed at 80% power); (4) report the Predictive baseline in the main tables
and text; (5) cite and engage with the open-versus-closed-loop and
coordinated-omission literature. Every point is answered in
`paper/response_R5.tex`.

### Point 2: open-loop supplementary runs (fixed before any run)

- `r5_open_trace`: Fixed, Default, Responsive, Balanced and Predictive with
  the open-loop generator (even arrivals, request pool 3000, as `r4_eq_open`)
  under the NASA-HTTP trace, runs 1-10 (closed-loop counterpart: `aws_trace`
  runs 1-3 and `r4_explore` runs 4-10, 10 runs per configuration).
- `r5_open_factorial`: the eight corners of the 2x2x2 factorial design with
  the open-loop generator, bursty load, runs 1-5 (closed-loop counterpart:
  `aws_factorial`, runs 1-5).
- Both at the original load of testbed B, so that each open-loop cell has a
  closed-loop twin with the same schedule of requests per second.
- Analysis fixed in advance: per workload, violations, p95* and pod-seconds
  of each configuration with each generator; whether the ranking of the
  configurations by violations changes between generators; for the
  factorial, the main effects and interactions estimated as for
  `aws_factorial`, compared between generators.
- On a sixth cluster (b6, Kubernetes v1.37.0, c7i-flex.large as clusters
  1-3). The account's vCPU limit (64) allows one more cluster of five
  machines next to the five running.

### Point 2: results (8 December)

- Cluster 6 finished both batches at 17:03 PKT: 40 `r5_open_factorial` and
  50 `r5_open_trace` runs, all valid. Fetched, committed and the cluster
  destroyed. Clusters 5 (`r4_k8s135`, 120 runs) and 1 (default, 184
  revision-4 runs) were fetched, committed and destroyed the same day.
- The closed-loop trace twins of runs 4-10 (`r4_explore`) were spread over
  clusters 1-3 by `--shard`. Clusters 2 and 3 were still running other
  batches, so only those 25 run directories were copied from their load VMs
  (`tar` under `nice -n 19 ionice -c3`, no compression, to leave the running
  experiments undisturbed); the full fetch of clusters 2 and 3 follows when
  they finish.
- Analysis as fixed in advance, by `analysis/open_closed.py`. Until the final
  re-analysis of all testbed-B runs, `results/testbed_b/processed/run_metrics.csv`
  still holds the 342 runs of revision 2 (the testbed-B macros group runs by
  configuration name and would otherwise mix the new batches in). The script
  therefore reads a full re-processing of `results/testbed_b/raw` (769 runs,
  `analyze.py` with `HPA_OUT` set to a scratch folder) through `HPA_RUNS`;
  its outputs are `results/testbed_b/processed/open_closed_*.csv` and
  `paper/tables/open_closed_{trace,factorial}.tex`. The final pass writes the
  full re-processing to `processed/` and reruns the script without `HPA_RUNS`.
- Validity: both generators offered the planned load (at least 100% of the
  requests in every cell). Share of each second's requests in its busiest
  100 ms: Locust 57% (trace) and 68% (factorial), open loop 11% and 10%.
- The closed-loop factorial effects reproduce the published factorial table, panel (b),
  exactly (target -8.1 pp, window +5.2 pp, +997 and -905 pod-seconds), so the
  selection reads the same runs as the paper.
- Trace: with Locust Fixed 1.6%, Responsive 3.1%, Predictive 3.9%,
  Balanced 5.0%, Default 5.5% violations, 9 of 10 pairs significant (Welch,
  Holm). With the open loop no run above 0.01%, p95* at most 8 ms (Locust
  185-259 ms), 0 of 10 pairs significant. Pod-seconds still differ: Default
  stayed at 2 pods (1200 pod-s) against 2400 for four fixed pods.
- Factorial: mean violations per corner 7.9-23.4% with Locust, at most
  0.07% in any open-loop run; 151 of the 155 violating requests left were
  failed requests. Effects on violations: target -8.1 -> +0.02 pp, window
  +5.2 -> +0.03 pp (difference between generators p < 0.001 for both, Holm).
  Effects on pod-seconds kept their sign but shrank: target +997 -> +655,
  window -905 -> -408 (both p < 0.001). Failed requests of the 60 s window:
  +20.9 -> +7.6 per run (p < 0.001).
- Reading: in both experiments the open loop did not reverse the ranking (as
  on testbed A) but removed the violations and the differences in them (as in
  the main experiment of testbed B). The effects of the settings on capacity
  and the failed requests of a short window did not depend on the generator;
  their effects on violations did. So the generator changes the advice (with
  Locust a 50% target buys fewer violations; with the open loop it only adds
  pods).
- Two fixes made on the way, neither changing a published number:
  `analyze.py` gives warm-up workloads (TeaStore, no `onsets_s`) a single
  phase from t = 0 instead of crashing; `paper_numbers.py` computes the
  long-run macros from `aws_long` only, the batch the text describes (the new
  `r4_long` runs had changed four macros; they are added with their own
  analysis in the final pass). After both, `numbers.tex` differs from before
  only by the new `oc*` macros.

### Cluster b4 (TeaStore) fetched (8 December)

- Queue finished 14:01 UTC; `r4_ts` 60 of 60 runs done (the second pass
  `r4_ts2` found nothing left). 120 finished TeaStore runs were added to
  `results/testbed_b/raw/` (4 configurations x 3 workloads x 10; the shard
  of each cluster is in the run names), each with `done.json`.
- The VM's `results/testbed_b/ts_cal2_top.txt` is not the calibration-2
  sample: its timestamps (20:13-20:56 UTC, 6 December) fall in the lost hour
  before calibration 2 started (21:07 UTC), when no run was going. It is kept
  as `clusters/b4/ts_idle_before_cal2_top.txt`; `clusters/b4/ts_cal2_top.txt`
  stays the sample from `/home/ubuntu/ts_cal2_top.txt` committed in 3cbd661.

### TeaStore: results (8 December)

- `analysis/teastore.py`: the main experiment's analysis unchanged
  (`stats.main_comparisons`: Welch, permutation test, Hedges' g, Holm within
  each family of six), each comparison set against the CPU-bound application
  on testbed B (`aws_main`; the matched-load `r4_eq` is added once all its
  runs are in), plus two parts that were not planned before the results:
  failed requests during the start-up of new WebUI pods (90 s after a new pod
  is ready in the EndpointSlice, the window from the second pilot) with the
  windows' coverage as a chance baseline, and a descriptive split of each run
  into halves with the WebUI's CPU time per page action. Run metrics of the
  120 runs were processed separately (`HPA_RUNS`), as for point 2.
- All 120 runs valid (no INVALID or FAILED run, no Locust CPU warning).
  81 of 108 comparisons significant.
- Steady: every HPA configuration had fewer violations than Fixed (21.5-28.4%
  against 68.2%); Fixed's users synchronised (85% of each second's requests
  in its busiest 100 ms, HPA at most 18%) with its pods at about half their
  CPU limit. Bursty and periodic: Fixed fewest (43.2% and 36.3%; HPA
  46.0-50.7% and 47.7-50.3%); Default and Balanced significantly worse under
  bursts (p = 0.002, 0.026), Responsive not (p = 0.146); all three under
  periodic load (p < 0.001).
- Every HPA run went from 2 to 10 pods; HPA failed 2.1-4.2% of requests
  (Fixed at most 0.09%), received 56-79% of the scheduled requests (Fixed at
  least 97%: coordinated omission), and held 1.6-2.3 times the pod-seconds.
- 96% of the HPA's 203,669 failed requests (nearly all 10 s timeouts) ended
  within 90 s after a new pod became ready; these windows covered 42% of a
  run on average (26-62%); share above coverage in all 90 runs. WebUI CPU per
  page action: 11-40 ms for the HPA configurations (11-30 ms in the second
  half), 5.3-6.4 ms for Fixed's warm pods: the cold JVM's warm-up is read as
  load and the HPA scales to its maximum.
- Halves (descriptive): steady, second half HPA 4-12% against Fixed 68%;
  bursty, second half HPA 44-50% against Fixed 40%.
- Against the CPU-bound application (aws_main): 45 same, 17 opposite, 19 only
  TeaStore, 17 only CPU-bound, 10 neither; pod-seconds 15 of 18 same.
- Fix on the way: `analyze.py` used the plan's SLA (250 ms) instead of the
  configuration's (TeaStore 200 ms) in the 10 s time series only; run-level
  metrics already used the configuration's SLA. No published number changes.

### Operator address changed; cluster b3 fetched (8-9 December)

- About 21:20 PKT on 8 December the laptop's public IPv4 address changed, so
  the SSH rule of clusters b2 and b3 (`admin_cidr`, the operator's /32) no
  longer matched and the watchers saw no output for about two hours. The
  runs on the clusters were not affected: queues, watchdog and collectors
  run on the clusters themselves. 23:35 PKT: the two SSH rules were changed
  to the new address with `aws ec2 modify-security-group-rules` (what
  `testbed.py start` does with `terraform apply`); nothing else changed.
- Cluster b3 (shard 2/3) finished its queue at 23:5x PKT; 225 finished runs
  merged into `results/testbed_b/raw` and verified (every "done" line in the
  run logs has its run directory and the same number of files), committed in
  8f41ae9, cluster destroyed and workspace deleted (00:04 PKT, 9 December).
- Cluster b2 (shard 1/3) is still running `r4_k6`; until it finishes, every
  shared revision-4 batch lacks the repetitions r with r mod 3 = 1, so these
  batches are analysed only after b2. The Kubernetes v1.35.11 batch is
  complete (cluster b5) and is analysed now; its reference (aws_main plus the
  bridge runs) gains bridge run 13 from b2.

### Kubernetes v1.35.11: results (9 December)

- `analysis/k8s_version.py` on all 1,113 runs (run metrics processed
  separately with `HPA_RUNS`, as for TeaStore): the 120 v1.35.11 runs against
  the same combinations on v1.37.0 (aws_main plus the bridge runs so far,
  12 runs per combination; the bridge's run 13 comes from b2).
- Release notes of v1.36.0 and v1.37.0 (official changelogs): no change to
  the HPA's defaults (tolerance, 15 s period, 300 s scale-down window, CPU
  initialisation period, readiness delay). Scale-to-zero is on by default in
  v1.37 but needs minReplicas 0 and object or external metrics. v1.37 acts at
  once on a newly created HPA (PR 138294), which happens before our load
  starts (the runner waits until the HPA has read CPU), and defers a sync
  until the controller has seen its own status write (PR 139025).
- None of the 72 same-combination comparisons significant after Holm
  (smallest adjusted p 0.054, Default's bursty p95). Violations differed by at
  most 2.2 pp (HPA) and 1.1 pp (Fixed, no autoscaler); pod-seconds by at most
  8%.
- Main comparisons: 70 same, 0 opposite, 6 only v1.35, 9 only v1.37, 23
  neither; violations 11 of 18 same, none reversed, the three significant on
  one version only all under periodic load.
- Equivalence statement `k8s` (margins fixed before the runs): shown for
  pod-seconds in 9 of 12, p95 in 2 of 12, violations in 0 of 12. Reported as
  "no finding reversed, differences of a few points not excluded".

## Final pass (9 December)

### Cluster b2 fetched; all clusters gone

- Queue of b2 finished 03:18 UTC. The AWS login had expired, so the watcher
  stopped before fetching (as designed); after the operator's login at
  06:43 UTC it fetched, verified and pushed the runs (b7186e2b) and destroyed
  the cluster and its workspace. No instance remains in the account.
- Testbed B now holds 1,377 run directories. Every revision-4 and -5 batch is
  complete as planned (r4_eq 120, r4_eq_open 120, r4_k6 120, r4_poisson 60,
  r4_explore 126, r4_long 12, r4_predictive 40, r4_equiv 60, r4_bridge 36,
  r4_k8s135 120, r4_ts + r4_ts2 120 finished, r5_open_trace 50,
  r5_open_factorial 40) plus 14 pilot and calibration runs.

### Run selection fixed before the final analysis

Several scripts select testbed-B runs by configuration and workload only.
With all batches in one `run_metrics.csv` they would have pooled the pilots,
the bridge runs (11-13) and the v1.35.11 runs into the main configurations,
and `factorial.py` would have pooled the open-loop corners with the
closed-loop ones. New `analysis/batches.py` (`study_runs`) drops the pilots
and calibrations and the two batches analysed in their own scripts
(`r4_bridge`, `r4_k8s135`); used by `testbed_b.py`, `factorial.py`,
`paper_numbers.py` and, for references without a named batch,
`equivalence.py`. `factorial.py` also keeps Locust runs only. The batches
planned as further repetitions are still pooled (r4_explore runs 4-10, r4_long
runs 3-5, r4_equiv runs 6-10). `tbNRuns` now counts the first campaign
(aws_*), as the text describes it. The half-hour drift check includes r4_long.

### Generators and matched load: analysis fixed before looking at the results

Written before any result of r4_eq, r4_eq_open, r4_k6 or r4_poisson was
looked at. Script `analysis/generators.py`.

- Cells: the four main configurations under the three workloads, at two
  loads (original: steady, bursty, periodic; matched: the -eq workloads) and
  with four generators: Locust (closed loop; aws_main and r4_eq, ten runs),
  our open-loop generator with even arrivals (aws_open and r4_eq_open, five),
  the same with Poisson arrivals (r4_poisson and r4_eq_open, five) and k6
  (r4_k6, five). Pilots excluded.
- Validity: offered load (share of the planned requests sent) and arrival
  synchronisation per generator and load; the open-loop generator's lag
  behind its schedule; for k6, whether it sent every planned request.
- Major 1 (matched load): the relative load in pods' worth of requested CPU
  computed as in `normalise.py` from the r4_eq runs, against testbed A's; the
  main comparisons (six pairs per workload and metric, Welch, Holm within the
  family of six) on r4_eq; their agreement with testbed A classified as in
  `testbed_b.py` (same / opposite / only A / only B / neither) and set
  against the agreement at the original load.
- Major 3 (generators): per load and generator, the same main comparisons on
  violations, p95* and pod-seconds. For each open-loop generator against
  Locust, and for Poisson against even arrivals and k6 against even
  arrivals, the comparisons are classified in the same way (same / opposite
  / significant with one generator only / neither). The question is whether
  the open-loop generators agree with each other and how each differs from
  Locust; in particular whether at the matched load Locust's ranking is
  reversed (as on testbed A) or its differences removed (as at testbed B's
  original load).
- Equivalence: the pre-registered statement `k6` (k6 against even arrivals at
  the matched load) and `fixed8` (now including eight fixed pods at the
  matched load), from `equivalence.py`.

### Forecast horizons: comparisons fixed before looking at the results

Written before any result of r4_predictive was looked at. Added to the
supplementary comparisons of `testbed_b.py` (each family one study, one
workload and one metric, Holm; corrections over all supplementary comparisons
as before): `predictive60`, the 60 s horizon against each main configuration
and against the 30 s horizon, under each workload; `predictive90`, with the
slow start, the 90 s horizon against Default and against the 30 s horizon
(bursty). The 60 s horizon appears as its own row in the main table of
testbed B, the 90 s horizon in the slow-start group of the supplementary
table.

### Generators and matched load: results (9 December)

`analysis/generators.py` on the full re-processing (1,377 runs). Every cell
has the planned number of runs (ten for Locust, five otherwise).

- Validity: our open-loop generator and k6 sent at least 99% of the planned
  requests in every run (even arrivals 100%); 99% of the open-loop requests
  left within 0.5 ms of their schedule (at most 32 ms late at the matched
  load). Locust sent 99.5-100% at the original load but only 86.5-100% at
  the matched load (closed loop: users wait for slow answers). Share of each
  second's requests in its busiest 100 ms: Locust 80% (original) and 42%
  (matched), even 10%, Poisson 15-18%, k6 10-11%.
- Relative load: at the matched load testbed B needed 4.6 pods' worth of CPU
  under steady load (testbed A 4.6), 8.5 at the burst peak (A 8.8) and 8.7 at
  the periodic peak (A 8.3); four fixed pods used 112%, 74% and 113% of their
  CPU request (A 103%, 70%, 100%). The scaling reached testbed A's relative
  load.
- Agreement with testbed A (108 main comparisons): original load 16 same,
  3 opposite, 3 only A, 60 only B (24 with the sign changed), 26 neither;
  matched load 20 same, 0 opposite, 2 only A, 45 only B (3 with the sign
  changed), 41 neither. Directions differing from testbed A: 27 -> 3. The
  steady-load result of the original load (Default worst, four fixed pods
  best) is gone: at the matched load four fixed pods had the most
  violations under steady load (62.7%, HPA 2.7-3.0%), as on testbed A.
- Generators at the original load: the three open-loop generators gave the
  same picture (no violations under steady and periodic load; under bursts
  even 0.0-1.0%, k6 0.0-0.9%, Poisson 0.0-8.1%). Against each other: no
  opposite direction in violations or p95*, one in pod-seconds (Poisson vs
  even). k6 against even: 18 of 18 violation comparisons not significant
  with either, 11 of 18 pod-second comparisons significant in the same
  direction with both.
- Generators at the matched load: the ranking reverses under steady load.
  Locust: four fixed pods 62.7% violations, HPA 2.7-3.0%. Open loop: four
  fixed pods 0.0% with every generator, HPA 19.5-42.4%. Under periodic load
  four fixed pods were worst with every generator (Locust 35.8%, open loop
  43.9-51.8%). Under bursts everything was overloaded with the open loop
  (42.0-67.6%; peak demand 8.5 pods). The open-loop generators never
  disagreed with each other in direction at the matched load; Locust's
  violations and p95* disagreed in direction with even arrivals in 5
  comparisons, with Poisson in 2 and with k6 in 1.
- Explanation, found after looking at the results (descriptive, not
  planned): at the matched load many open-loop runs of the HPA
  configurations collapsed. Under steady load the HPA starts at two pods,
  below the 4.6 pods' worth of demand; the overloaded pods failed their
  liveness probes and restarted, at some sample no pod was ready, the HPA's
  CPU metric was unavailable for up to 230 s and the runs failed 15,000-28,000
  requests. Other runs of the same cells scaled in time and had 2-11%
  violations, so these cells are bimodal (means of five runs with wide
  intervals). No Locust run at either load, and no run at the original load,
  ever had zero ready pods; Locust's users wait for answers, so the offered
  load falls while the pods are overloaded and the HPA catches up. Columns
  `no_ready_runs` and `restart_runs` were added to `gen_cells.csv` for this.
- Reading: with an established open-loop tool (k6) and with random arrivals
  the open-loop result stands; the generator effect is not an artefact of
  our generator. At testbed A's relative load the closed loop and the open
  loop rank the configurations in opposite order under steady load, as on
  testbed A under bursts. The mechanism differs from testbed A's: an open
  loop exposes an overload that the closed loop hides.

### Equivalence tests and text (9 December)

`analysis/equivalence.py` now selects the study's runs (`batches.study_runs`)
and adds the second-campaign statements with the margins fixed earlier in this
notebook. Results (Table S12):

- Eight fixed pods, original load: not worse than every HPA configuration in
  all 18 non-inferiority tests (violations and p95). At the matched load it is
  worse in violations in all 9 tests (the 90% CI lies above zero in each);
  the article now says "at the original load" wherever it says that eight
  fixed pods did no worse.
- Pre-stop delay on testbed B: 3 of 6 equivalence tests shown (pod-seconds
  under bursty and periodic load, violations under periodic load).
- Rebuilt clusters (bridge, 3 runs per combination against 10): equivalence
  shown only for pod-seconds of 5 of 12 combinations; the runs are too few for
  violations, but no mean differed by more than a few points. Reported as
  such, not as equivalence.
- k6 against even arrivals at the matched load: 8 of 36 tests shown, mostly
  four fixed pods' pod-seconds (which cannot differ) or cells with no
  violations. Where runs collapsed the levels differ (Default bursty 42% with
  k6 against 68% with even arrivals); the ranking does not. The article states
  both.

Text: abstract, contributions, testbeds, supplementary experiments, results
on testbed B (matched load, generators, baselines), discussion, threats,
conclusion, Table S7 rows, Table S9 caption, new Table S12, and the R4 and R5
responses were updated. `paper_numbers.claim_checks()` asserts the sentences
that state a direction or significance in words.

### One consolidated response letter (9 December)

Decision (Ali): earlier response letters are not rewritten. `response_R1.tex`
to `response_R5.tex` are frozen as last shown to the supervisor (R2 to R5
restored to commit d3991962) and `paper/build.py` no longer regenerates them.
`paper/response_R6.tex` answers every comment of R1 to R5 in one place,
grouped by topic, with an index of all comments, and describes the manuscript
as it is now, saying where an earlier answer was superseded.

## Page-by-page quality audit (10 December)

Every page of the article (18), the supplement (6) and R6 (8) was inspected
in the compiled PDF. Fixed:

- Figure 5(b): bars of a workload now adjacent, zero bars marked on the
  axis and labelled 0, legend above the panels, name "Responsive + drain" as
  in the text; the steady workload is left out because Responsive terminated
  no pod there (caption says so).
- All figures: gridlines behind the data; Figure 3(b) shows the 250 ms SLA
  line with plain tick labels and no second legend; Figure 6(a) legend in two
  rows; trade-off panels start at 0; calibration legend clear of the lines.
- Table VIII: the "Predictive, 90 s" slow-start row showed n = 0 and "nan"
  because `testbed_b.py` appended "-slow" to a name that already had it.
  The row now shows its 10 runs (17.3 %, as the text already said), and the
  script refuses to write a row without runs.
- Negative zeros ("-0.00", "-0.0") removed from Table VII(b) and five macros
  (`paper_numbers.py`, `open_closed.py`); minus signs in Table S12; three
  significant digits throughout Table S11; no thousands separators in
  Table IX, as in the other tables.
- Table I: ragged-right columns (no stretched word gaps), space between rows.
- References: capitals protected (Kubernetes, ARIMA, QoS, IaaS, CPU, PEAS,
  Docker, NASA Kennedy Space Center, Florida, ...); page ranges with "--".
- TeaStore text: "250 millicores" instead of "250 m"; one overfull line in R6.

Not changed, for the supervisor to decide: the abstract has about 430 words,
above the usual journal limits (about 200 to 250 words).

## Abstract shortened to 276 words (11 December)

At the supervisor's request (at most 280 words) the abstract was cut from about
430 to 276 words; it keeps every finding and generated number. The
supervisor's Overleaf edit of the same day (one affiliation footnote for all
NUCES authors) was merged, with the missing ", " between two email addresses.

## R5-2 and R5-4 answered directly in R6 (14 December)

Feedback on the revision said that R5-2 (open-loop generator in a
supplementary experiment) and R5-4 (Predictive baseline in the main tables,
with an honest reading) were not incorporated and that the 60 s runs were
pending. That wording matches the previous letter, which marked those runs as
pending. All of them had already finished and are in the manuscript (Table V,
Table VII, Table VIII, subsection "Trace and factorial design"). R6 now opens
each of the two answers with a direct statement of what was done and where,
lists where the forecast-based controller did worse, and says that nothing is
pending any more. No new runs and no change to the manuscript.

## Supplementary references removed from the article (23 December)

The Journal of Cloud Computing's technical check asked us to upload the
supplementary file or remove its citations; the supervisor chose removal. All
references to Tables S1-S12 and Figure S1 were removed from main.tex, and
"supplementary experiments" became "additional experiments". No result or
number changed. The Data Availability Statement now says that the scripts in
the repository produce the full results. supplementary.tex stays here.

The supervisor's Overleaf edits of 20 December were merged in the same step:
author list and order, contributions, corrected correspondence email, arabic
table numbers, and figures named img-*.pdf next to main.tex (copies of
paper/figures/*.pdf; copy them again if a figure is regenerated). main.tex here
is identical to the Overleaf file.

## Final format check before submission (23 December)

All 18 pages were checked. Figure 5(a) showed all configurations in the colour
of "Responsive + drain"; it is now grey and the legend belongs to panel (b).
Figures embed TrueType instead of Type 3 fonts (same images). Small wording
fixes, no result changed: "in this revision", "500 m", runs per corner written
the same way, "SLA-adaptive" in the reference list.
