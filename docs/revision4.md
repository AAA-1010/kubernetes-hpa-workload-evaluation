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
