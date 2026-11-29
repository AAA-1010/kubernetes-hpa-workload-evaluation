# Revision 2: plan

Second review (`Review/R2.tex` on Overleaf): research quality 7/10, Q1
readiness 6/10, major revision. Main weakness named: the experimental design
(single laptop, few workloads, few repetitions). The instructor gave no
deadline; quality comes first.

## Idea

Keep the laptop results as **testbed A** and repeat the study on a dedicated
**testbed B** in AWS: a multi-node Kubernetes cluster (kubeadm, same
Kubernetes version as kind) with the load generator on its own VM. Run the new
experiments (more repetitions, factorial design, new workloads, predictive
baseline, long runs) on testbed B. The article then reports which findings
hold on both testbeds and which were properties of the laptop.

AWS account: Ali's own account on the Free plan (about $200 in credits, part
used by CloudScale). Free-plan limits: only Free-tier-eligible EC2 types
(largest: c7i-flex.large and m7i-flex.large, 2 vCPU); never upgrade the plan;
no Organizations. Region: Mumbai (ap-south-1). A new IAM user and policy for
this project only, created by Ali in the console; nothing shared with
CloudScale.

## Reviewer points and planned changes

| # | Concern | Planned change |
|---|---|---|
| 1 | Single-node laptop testbed | Testbed B: multi-node cluster in AWS, load generator on its own VM |
| 2 | Workload diversity | Memory-bound and I/O-bound request types; a trace-driven workload from a public web trace; a slow-starting variant of the app |
| 3 | Statistical power | 10 repetitions per main cell on testbed B; power analysis (smallest detectable effect) for both testbeds |
| 4 | Shared hardware | Testbed B separates cluster, load generator and analysis; monitoring overhead measured |
| 5 | Closed vs open-loop reversal | Open-loop generator on testbed B for all workloads; report which conclusions depend on the generator |
| 6 | Baselines | A predictive autoscaler (forecast-based, written for the study and published), plus the existing fixed and cost-matched baselines; rationale for each baseline |
| 7 | Narrow algorithmic contribution | Reframe the contribution as an evaluation method (framework section) and state that no new controller is claimed |
| 8 | Parameter interactions | 2x2x2 factorial design (CPU target x scale-up policy x scale-down window) with interaction effects |
| 9 | Real-world validation | Testbed B on real cloud VMs; trace-driven workload. Production traffic is not available and is stated as a limit |
| 10 | Cost model | Cost in US dollars from node-hours (EC2 price), with bin-packing of pods on nodes, next to pod-seconds |
| 11 | Short runs | 60-minute runs for a subset of cells |
| 12 | Practical recommendations | Check the pre-stop delay and the scale-down recommendation on testbed B and with the slow-starting app |
| 13 | Related-work positioning | Comparison table against the closest HPA evaluation and tuning studies |
| 14 | Independent reproduction | Testbed B is built from a fresh clone of the public repository with documented steps; results compared with testbed A |
| 15 | Multiplicity | Correction across all reported comparisons (Holm and Benjamini-Hochberg), next to the per-family results |

## Order

1. Analysis-only changes on the existing data (points 10, 13, 15, power).
2. Testbed B: IAM policy (Ali), infrastructure as code, cluster, smoke test.
3. Main experiment on testbed B (closed and open loop), then factorial,
   workloads, predictive baseline, long runs.
4. Article, response to R2, Overleaf, GitHub.

## Steps (44)

Phase 1, laptop and preparation (no AWS needed)
1. Read the second review
2. Plan per reviewer point
3. Factorial configurations (8 HPA manifests, `fx-*`)
4. Factorial runs on the laptop: 8 corners x bursty x 5 reps (40 runs, ~8 h, overnight)
5. Correction across all comparisons (Holm and Benjamini-Hochberg)
6. Power analysis: smallest detectable effect per comparison
7. Cost in US dollars (node-hours, bin-packing)
8. Related-work comparison table
9. IAM policy for testbed B and a console guide for Ali
10. Terraform for testbed B (VPC, security group, 5 VMs)
11. kubeadm bootstrap scripts (control plane, 3 workers, load VM)
12. Runner changes: run on the load VM against a remote cluster
13. New workloads: memory-bound, I/O-bound, trace-driven, slow start
14. Predictive (forecast-based) autoscaler
15. Short pilot runs of the new pieces on the laptop
16. Factorial analysis (main effects and interactions)

Phase 2, Ali (about 10 minutes, when back)
17. Create the IAM policy and attach it
18. `aws login` in his own terminal

Phase 3, testbed B in AWS
19. Prices and vCPU quota; exact cost estimate
20. `terraform apply`
21. Cluster, Metrics Server, images
22. Smoke test and pilot runs
23. Main experiment, closed loop, 10 reps (120 runs)
24. Main experiment, open loop (60 runs)
25. Factorial on testbed B (40 runs)
26. New workloads (about 48 runs)
27. Predictive baseline (15 runs)
28. 60-minute runs (8 runs)
29. Copy results, `terraform destroy`
30. Actual spend from Cost Explorer

Phase 4, analysis and article
31. Process testbed B data
32. Testbed A vs B comparison
33. Statistics, numbers, figures
34. Method section
35. Results section
36. Discussion, evaluation framework, recommendations
37. Related work
38. Threats, conclusion, abstract
39. Response to R2
40. Proofreading pass

Phase 5, publish
41. Overleaf upload and compile
42. GitHub commit and push
43. Notes
44. Final report to Ali
