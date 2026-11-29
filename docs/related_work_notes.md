# Closest HPA studies: what each one reports (revision 2)

Read on 29 November 2026 from the publishers' pages, for the comparison table
in the Related Work section. Only facts stated on the pages are listed; a
dash means the accessible text did not say.

| Study | What it varies | Testbed | Workloads, generator | Comparison | Code |
|---|---|---|---|---|---|
| Nguyen et al. 2020 (Sensors, 10.3390/s20164621) | Metric source (Kubernetes resource metrics vs Prometheus custom metrics), scraping period, readiness settings, cluster size | 1 master + 4 worker VMs on one physical machine, Kubernetes 1.15 | Two traffic levels (about 1,800 then 600 req/s, 300 s runs), Gatling | HPA variants; counts failed requests during scaling | - |
| Casalicchio 2019 (Cluster Computing, 10.1007/s10586-018-02890-1) | Relative vs absolute CPU usage measures; a variant of the Kubernetes algorithm using absolute measures | - (full text behind login) | "different workload scenarios" (abstract) | Kubernetes algorithm vs the variant | - |
| Taherizadeh and Stankovski 2019 (Computer Journal, 10.1093/comjnl/bxy043) | New dynamic multi-level threshold method (HPA is one of seven baselines) | 12 hosts at an academic cloud provider | Five synthetic patterns and a FIFA World Cup 98 trace; httperf | Seven autoscaling methods | - |
| Pozdniakova et al. 2024 (Electronics, 10.3390/electronics13071242) | HPA CPU threshold, adjusted from data to meet an SLA | Azure Kubernetes Service, 1 master + 4-5 workers; Gatling on a separate VM | CPU-intensive application, real-world workload traces | Default thresholds | github.com/olesiapoz/sata |
| Augustyn et al. 2024 (Applied Sciences, 10.3390/app14020646) | HPA maximum replica count, from a load profile (maximum entropy) | Production system storing medical records (Poland) | Load profile from the real system; Gatling | Cost of extra nodes | - |
| Serracanta et al. 2025 (IEEE Access, 10.1109/ACCESS.2025.3526751) | Stability of the HPA control loop over a graph of services | Control-theory model, numerical simulation and a real testbed | - | Model vs testbed | - |

None of these varies the `behavior` section (scale-up policies, scale-down
stabilisation window) or measures interactions between HPA parameters, and
only Nguyen et al. count failed requests during scaling (scale-up, not pod
termination at scale-down).
