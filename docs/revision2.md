# Revision 2: lab notebook

Second review (`Review/R2.tex` on Overleaf, 29 November 2026): research
quality 7/10, Q1 readiness 6/10, major revision, 15 concerns. The plan and the
mapping from concerns to changes are in [revision2-plan.md](revision2-plan.md).
This file records what was run, how, and everything that went differently
from the plan.

## Testbed A (laptop): factorial design

Plan key `revision2` in `experiment/plan.json`: the eight corners of a 2x2x2
design (`k8s/hpa/fx-*.yaml`: CPU target 80/50%, scale-up default or 2 pods
per 15 s, scale-down window 300/60 s), bursty workload, 5 runs each, all in
one random order (seed 20261129).

```bash
python experiment/setup_cluster.py --reuse-images --env-name environment_revision2.json
python experiment/run_experiments.py --batch revision2
```

- 29 Nov 2026, 01:20: cluster re-created (same node image digest, same
  application image `sha256:a7eae902...`, same Locust image); environment in
  `results/environment_revision2.json`.
- 01:21: runner started (40 runs, about 8 h). Log: `results/run_log_revision2.txt`.
- While the runs were in progress the laptop was also used, lightly, for
  editing files, at Idle priority for `analysis/stats.py` (a few seconds),
  and for reading six articles in a browser (about 10 minutes, during run 2).

- 08:55: all 40 runs done, none invalid. Largest sampling gap 7.6 s
  (`fx-t80-u2p-d300__bursty__r1`), below the 20 s limit; the other 39 runs
  stayed below 5.1 s.
- Analysis (`analyze.py`, `failures.py`, `lifecycle.py`, `stats.py`,
  `factorial.py`, `paper_numbers.py`): the comparisons of the main experiment
  and the one-factor study are unchanged (same 186 rows, identical means and
  p-values); the counts over all runs now include the factorial runs.
- `response_R1.tex` is frozen as sent: `paper/build.py` no longer rewrites
  its numbers.
- Factorial result (testbed A): the scale-down window and the CPU target have
  significant main effects on pod-seconds and p95 latency, the window on
  failed requests; no interaction is significant for any metric, and no term
  is significant for the SLA violation rate after Holm correction
  (`results/processed/factorial.csv`, `paper/tables/factorial.tex`).
- Replication check (`factorial_replication.csv`): four corners are
  identical, with the documented HPA defaults filled in, to configurations of
  earlier sessions (Default and three one-factor variants). None of the 16
  comparisons (4 pairs x 4 metrics) differs, smallest raw p = 0.13; with 3
  earlier runs only differences of about d = 2.45 were detectable.

## Testbed-B code: laptop pilot

- `app/Dockerfile.r2`: `hpa-web:1.1` is built on top of `hpa-web:1.0` with
  only `app.py` replaced, so Python, libraries and server settings are
  identical between the images (and nothing is downloaded to build it). The
  same file is used on testbed B.
- Pilot plan `experiment/plan_pilot_b.json` (not committed; generated from
  `plan_aws.json` with the kind network, two identical target URLs to exercise
  the multi-target path, 300 s workloads and a synthetic trace): six runs
  (predictive, `/io`, `/mem`, slow start, open loop, trace). Results in
  `results/pilot_b/` are not used in the article.

- Pilot results (29 Nov 2026, 09:00-09:39, all six runs valid):
  - `/mem` (16 MB): about 19 ms of CPU per request at low load, against
    12.5 ms for `/work` (docs/pilot.md), so this size mixes memory traffic with
    extra CPU; median latency 322 ms with two pods at the base load. To be
    calibrated (below).
  - slow start: new pods became ready 33-35 s after creation (3-5 s without
    the delay).
  - trace: requests sent per second matched the trace (45, 70, 95, 120 per s
    at the targets 45, 70, 95, 120).
  - predictive: the controller saw the burst 32 s after it began (metrics
    lag), scaled 2 -> 6 -> 10 pods within 15 s, then held for its 120 s window
    and removed one pod per 30 s.
  - open loop with two target URLs: exactly 120 requests/s during the burst;
    the overload failure of revision 1 appeared again (Unhealthy pods,
    restarts, `FailedGetResourceMetric`).
  - `/io` with 250 ms: every request took at least 250 ms, the SLA threshold,
    so the SLA metric is meaningless at that setting; during the burst two pods
    were overloaded (median 2.8 s) while CPU stayed near 30% and the HPA did
    not scale. The wait must be below the SLA: 150 ms is calibrated below.

## Calibration of `/mem` and `/io` (laptop, 29 Nov 2026, 09:39-10:16)

One pod, no autoscaler, users rising from 5 to 40 in 60 s steps (the
calibration workload of the first pilot), image `hpa-web:1.1`.
`python analysis/calibration.py <run> <csv>`; tables in
`results/processed/calibration_r2/`. Rules fixed before the runs: `/mem`
takes the tested buffer size whose CPU cost per request is closest to
`/work`'s; `/io` takes a wait below the 250 ms SLA at which one pod's
capacity is close to `/work`'s.

| Endpoint | CPU per request | One pod saturates at | p50 at 5-20 req/s |
|---|---|---|---|
| `/work` (reference, today) | about 10 ms | not reached at 40 req/s (403 m) | 33-36 ms |
| `/mem`, 8 MB | 12-18 ms (about 15) | about 30 req/s | 69-82 ms |
| `/mem`, 12 MB | 13-23 ms (about 18) | about 24 req/s | 28-104 ms |
| `/io`, 150 ms | about 2.7 ms | about 33 req/s (94 m) | 162-163 ms |

Decisions for testbed B (`experiment/make_plan_aws.py`): `MEM_MB=8` and
`IO_MS=150` (`IO_ROUNDS=1000`). `/mem` at 8 MB still costs about 1.5 times the
CPU of `/work`. At `IO_MS=150` a saturated pod uses about 94 m of CPU, 38% of
its request, so a CPU-based HPA with an 80% target cannot see the overload.
The first pilot measured 12.5 ms per `/work` request; today's 10 ms is within
the run-to-run variation of a laptop and does not change any setting of
testbed A.

## Testbed B (AWS)

- 09:35: `testbed.py apply` created the 15 resources. Terraform then tried to
  add a `Name` tag to the root volumes after launch, which the IAM policy
  forbids (tagging only while creating); the volumes carry `Project=hpa-eval`
  from launch. `main.tf` now sets only launch-time tags.
- 09:39: four nodes Ready (v1.37.0, containerd 2.4.2); both images on all
  workers. The last bootstrap step failed because `pkill -f 'http.server 8000'`
  matched its own SSH shell; fixed with `[.]`, and the environment was recorded
  by hand (`results/testbed_b/environment.json`). All clocks within a few
  microseconds of the Amazon Time Sync Service.
- 09:41: the first start of `aws_main` stopped immediately because the runner
  tried to record a kind environment; fixed (commit 9f60e67), restarted at
  09:43. The first run (`default__steady__r6`) was valid: no sampling gap,
  no restart, the pods ran `hpa-web:1.1` with the configured resources.
- 12:07: trace downloaded with Ali's approval: `NASA_access_log_Jul95.gz`
  from the Internet Traffic Archive (ita.ee.lbl.gov/traces/), 20,676,672
  bytes, SHA-256 `199109ed0f273e09...9d27488` (full value in
  `workloads/traces/trace_600s.json`). The site did not answer from the
  laptop, so the file was fetched on the load VM and copied over; both copies
  have the same SHA-256. The log itself is not committed.
- 12:10: `make_trace.py` run with the window fixed in its usage line before the
  download (commit ffbc151): 5 July 1995 (a Wednesday), 12:00-13:00 log time
  (UTC-4), 6 s bins, so 600 workload seconds. The window holds 6,165 requests,
  0-27 per bin, scaled to 20-120 users (mean 58). One of 1,891,715 log lines
  could not be parsed. The pattern is noisy from bin to bin; it was used as
  produced, without smoothing, since smoothing was not part of the declared
  method.
- `aws_trace` (15 runs: the four main configurations and the predictive
  baseline, 3 runs each) queued to start after the main queue has finished
  (`testbed.py queue --after-queue`, which writes its own script and waits
  for the running queue's "queue finished" line).
- 30 Nov, 08:17: `aws_main` complete, 120 of 120 runs valid. The queue then
  stopped: its `git checkout` of 03fd6ad refused to overwrite the load VM's
  untracked `results/testbed_b/environment.json` (the VM's own copy, with
  addresses; the committed copy has none). The laptop was asleep, so this was
  found at 10:47. The VM's copy was moved to `/home/ubuntu/environment_vm.json`
  and the remaining batches were queued again at the same commit
  (`aws_open` started 10:47). No run was affected; about 2.5 h were lost.

### Testbed B main experiment: first analysis (30 Nov, 11:00-11:40)

- Fetched 120 finished `aws_main` runs (162 MB raw). Validity: largest
  sampling gap 5.0 s (limit 20 s), no control-plane restart, every pod ran
  `hpa-web:1.1`. No address other than private 10.x cluster addresses is in
  the raw data.
- `analyze.py` (testbed-B paths) and the new `analysis/testbed_b.py`: the
  same pairwise tests as on testbed A (Welch, exact permutation, Holm within
  families of six), and each comparison classified across the testbeds.
- CPU time per request (CPU cores used / requests per second, main runs):
  testbed A 16.3-18.3 ms, testbed B 7.4-7.9 ms. The same workloads are
  therefore about 2.2-2.4 times lighter relative to a pod's CPU request on
  testbed B: four fixed pods are enough for the steady and periodic loads on
  B, but not on A.
- Testbed B, 10 runs per group: 79 of 108 comparisons significant after Holm
  within families (54 after Holm over all 108, 82 with Benjamini-Hochberg).
- Agreement of the 108 comparisons between the testbeds: 16 same direction,
  3 opposite, 3 only A, 60 only B, 26 neither. The three opposite results are
  all pod-seconds: Fixed against Default and against Balanced under the
  steady workload (the HPA held fewer than four pods on B), and Default
  against Responsive under bursts. No significant result for SLA violations,
  latency or failed requests reversed.
- Replicated on both testbeds: Responsive (no graceful termination) loses
  requests under the bursty and periodic workloads, and Balanced does not;
  under bursts every HPA configuration violates the SLA less than four fixed
  pods (significant for Default and Responsive on A, all three on B).
- Different on testbed B: under the steady load Default violates the SLA most
  (26.6% against 8.1-15.2%), because with an 80% target it settles at three
  pods; the fixed deployment is not under-provisioned on B, so it is no
  longer the worst configuration under steady and periodic load.

## Code added for revision 2

- `experiment/run_experiments.py`: `--batch <plan key>`; testbed-B settings
  (`docker_network`, several target hosts, app image and per-configuration
  environment, resources and extra manifests); `meta.json` records the
  endpoint and the testbed. With the testbed-A plan the behaviour is unchanged.
- `workloads/locustfile.py`, `workloads/openloop.py`: several target hosts
  (testbed B) and the endpoint to request; unchanged defaults.
- `workloads/shapes.py`: workloads that reuse a pattern with their own length
  (`like`), and trace-driven workloads.
- `app/app.py` (image `hpa-web:1.1`): `/io`, `/mem`, `STARTUP_DELAY_S`;
  `/work` unchanged.
- `k8s/predictive/`: forecast-based autoscaler (Holt's linear method).
- `infra/aws/`: IAM policy, Terraform, bootstrap scripts, driver for testbed B.
- `experiment/make_plan_aws.py` -> `experiment/plan_aws.json`.
- `analysis/stats_util.py`: Benjamini-Hochberg, t quantiles, smallest
  detectable effect (with tests); `analysis/stats.py`: corrections across all
  comparisons and detectable effects in `comparisons.csv`;
  `analysis/analyze.py`: node-seconds (immediate and Cluster-Autoscaler-like),
  per-workload run length, testbed-B paths; `analysis/factorial.py`.
- `analysis/paper_numbers.py`: macros for revision 2 (runs, smallest detectable
  effects for 5 and 10 runs per group, significance counts per family and
  across all comparisons, corrected p-values of the main SLA comparisons).
- `paper/response_R2.tex`: response letter, with `\todo` markers wherever a
  result is still to be measured.
- `workloads/make_trace.py`: builds the trace-driven workload from a public
  access log in Common Log Format (requests per bin, a fixed window, linear
  scaling to the plan's base and peak users) and records its provenance.
  Tested on a synthetic log first, then run on the NASA-HTTP July 1995 log
  (see Testbed B, 12:07).
- `infra/aws/testbed.py queue --after-queue`: queues batches behind a queue
  that is already running, without touching its script.

## Framework diagram (instructor's request, 29 Nov 2026)

- The methodology now opens with a framework diagram (Figure 1,
  `fig:framework`): experiment design and plan file, the per-run procedure of
  the runner with its validity check, the system under test on testbeds A and
  B, the raw data of each run, and the analysis that produces every reported
  result.
- Drawn by hand as vector graphics, not generated as an image:
  `paper/figures/framework.tex` (TikZ, compiled with the paper, in the
  paper's own fonts) is the source used in the article.
  `paper/figures/framework.drawio` holds the same diagram for editing in
  diagrams.net (app.diagrams.net, File > Open). A change made in one is not
  copied to the other automatically.
- Checked by compiling the whole article in a private scratch Overleaf
  project (16 pages, no errors, no overfull boxes; the figure is on page 5).

## Testbed B: remaining batches, teardown and cost (30 Nov - 2 Dec 2026)

- After `aws_main`, the queue ran the other six batches one after another
  without intervention (times from the run logs, load-VM clock in UTC):
  `aws_open` 60 runs (05:47-17:07), `aws_factorial` 40 runs (17:07-00:39),
  `aws_baselines` 60 runs (00:39-12:21), `aws_workloads` 39 runs
  (12:21-19:57), `aws_long` 8 runs (19:57-04:08) and `aws_trace` 15 runs
  (04:09-07:01). Every run was valid on the first attempt: largest sampling
  gap 5.0 s (the sampling interval), no control-plane restart. Locust printed
  no CPU warning in any of the 342 runs. The commit of each batch is in
  `results/testbed_b/commit_<batch>.txt`.
- The 60-minute periodic workload (`periodic-60`) was defined in the plan but
  not run; only `bursty-60` was in the queue. The response letter says so.
- 2 Dec 2026: all raw data fetched (`testbed.py fetch`, 342 runs, about
  486 MB), then the testbed destroyed at 19:07 (`testbed.py destroy`):
  15 resources destroyed, 5 instances terminated, no volumes or addresses
  left.
- Cost (AWS Cost Explorer, unblended, all paid from credits): 29 Nov
  US$9.10, 30 Nov US$11.23, 1 Dec US$11.22, 2 Dec US$1.24 at the time of
  reading (day not complete); US$32.79 in total so far.

## Analysis of all testbed-B batches (2 Dec 2026)

- `HPA_PLAN=experiment/plan_aws.json HPA_RAW=results/testbed_b/raw
  HPA_OUT=results/testbed_b/processed python analysis/analyze.py`, then
  `analysis/factorial.py` with `HPA_OUT`, then `analysis/testbed_b.py`
  (main comparisons, A vs B, 188 supplementary comparisons, exact permutation
  tests; about 10 minutes) and `analysis/tables_b.py` (agreement and
  node-cost tables).
- New macros in `analysis/paper_numbers.py`: p-values of all main
  comparisons on B (`pTbMain...`), detectable SLA differences on B,
  agreement per metric, generator checks on B, first and second half hour of
  the long runs.
- Main points (numbers in the article): with the open-loop generator every
  configuration met the SLA on B (at most 4.4% violations in any run), so the
  violations measured with Locust came from synchronised arrivals; the
  forecast-based controller had fewer violations under bursts at more
  pod-seconds and scaled up later than the HPA; the HPA never scaled the
  `/io` service (CPU about 15% of the request); the factorial design on B
  found significant effects of target and window on SLA violations (the 60 s
  window raised them, unlike the non-significant estimate on A) and two
  significant interactions (target x window for pod-seconds and failed
  requests); the long runs showed no drift of the violation rate between the
  two half hours (at most 3.3 points).
- Corrections made while writing: the response letter had said that
  60-minute periodic runs were made; they were not, and the letter now says
  so. Testbed B ran from recorded commits, not from a tag; the text now says
  "recorded commit".
