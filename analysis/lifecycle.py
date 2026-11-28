"""Relates failed requests to pod lifecycle and Service endpoint events.

Only runs recorded with the event watchers (revision 1 onwards) have
pods_watch.jsonl and endpoints_watch.jsonl. For each such run:

  * a pod's termination starts at the first watch event that shows its
    deletionTimestamp (host clock, millisecond resolution);
  * it leaves the Service when its EndpointSlice entry stops being ready;
  * a readiness drop is an endpoint that becomes not ready while its pod is
    NOT being deleted (the readiness probe failed under load).

Each failed request is then classified by what was happening when it
ended (start + latency: a reset or refused connection happens when the
request fails, not when it was sent): (1) within TERM_WINDOW seconds after a
pod's termination began (allowing WATCH_SLACK for watch delivery),
(2) otherwise during a readiness drop, (3) neither. As a chance baseline,
the script also reports which share of the run these intervals cover: if
failures were unrelated to them, about that share of failures would fall
inside by chance.

Outputs: results/processed/lifecycle.csv         one row per run
         results/processed/failure_offsets.csv   per failure: seconds after the
                                                 nearest preceding termination
Usage:   python analysis/lifecycle.py
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
RAW = REPO / "results" / "raw"
OUT = REPO / "results" / "processed"
TERM_WINDOW = 15.0  # s; covers the 5 s grace period plus kube-proxy reprogramming
WATCH_SLACK = 1.0  # s; a watch event reaches us shortly after the API server records it
FLAP_PAD = 2.0  # s added around readiness drops (probe period)


def read_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def union_length(spans: list[tuple[float, float]], start: float, end: float) -> float:
    spans = sorted((max(a, start), min(b, end)) for a, b in spans if b > start and a < end)
    total, cur_a, cur_b = 0.0, None, None
    for a, b in spans:
        if cur_b is None or a > cur_b:
            if cur_b is not None:
                total += cur_b - cur_a
            cur_a, cur_b = a, b
        else:
            cur_b = max(cur_b, b)
    if cur_b is not None:
        total += cur_b - cur_a
    return total


def in_any(t: np.ndarray, spans: list[tuple[float, float]]) -> np.ndarray:
    hit = np.zeros(len(t), dtype=bool)
    for a, b in spans:
        hit |= (t >= a) & (t <= b)
    return hit


def analyse_run(run: Path, duration: float) -> tuple[dict, pd.DataFrame] | None:
    if not (run / "pods_watch.jsonl").exists() or not (run / "done.json").exists():
        return None
    meta = json.loads((run / "meta.json").read_text(encoding="utf-8"))
    if meta["workload"] not in ("steady", "bursty", "periodic"):
        return None
    start = float((run / "requests.csv.start").read_text().strip()) - meta["docker_minus_host_s"]
    end = start + duration

    # Termination start per pod (first event showing a deletion timestamp).
    term_start: dict[str, float] = {}
    for ev in read_jsonl(run / "pods_watch.jsonl"):
        if ev.get("deletion_ts") and ev["name"] not in term_start:
            term_start[ev["name"]] = ev["host_ts"]

    # Endpoint readiness per pod over time, from EndpointSlice snapshots.
    slices: dict[str, dict[str, dict]] = {}
    not_ready_since: dict[str, float] = {}
    flap_spans: list[tuple[float, float]] = []
    left_service: dict[str, float] = {}
    for ev in read_jsonl(run / "endpoints_watch.jsonl"):
        slices[ev["name"]] = {e["pod"]: e for e in ev.get("endpoints", []) if e.get("pod")}
        current = {p: e for s in slices.values() for p, e in s.items()}
        ts = ev["host_ts"]
        def terminating(pod: str, at: float) -> bool:
            return pod in term_start and at >= term_start[pod] - 1.0

        for pod, e in current.items():
            ready = bool(e.get("ready"))
            if terminating(pod, ts) or e.get("terminating"):
                if not ready:
                    left_service.setdefault(pod, ts)
                if pod in not_ready_since:  # a readiness drop that ran into termination
                    flap_spans.append((not_ready_since.pop(pod) - FLAP_PAD, ts))
                continue
            if not ready and pod not in not_ready_since:
                not_ready_since[pod] = ts
            elif ready and pod in not_ready_since:
                flap_spans.append((not_ready_since.pop(pod) - FLAP_PAD, ts + FLAP_PAD))
        for pod in list(not_ready_since):
            if pod not in current:  # removed from the slice
                flap_spans.append((not_ready_since.pop(pod) - FLAP_PAD, ts + FLAP_PAD))
        for pod in term_start:
            if pod not in current and ts >= term_start[pod] - 1.0:
                left_service.setdefault(pod, ts)
    for pod, since in not_ready_since.items():
        flap_spans.append((since - FLAP_PAD, end))

    term_spans = [(t - WATCH_SLACK, t + TERM_WINDOW) for t in term_start.values()]
    req = pd.read_csv(run / "requests.csv")
    failed = req[req["success"] == 0]
    fail_t = (failed["start_ts"] + failed["latency_ms"] / 1000.0).to_numpy()         - meta["docker_minus_host_s"]
    keep = (fail_t >= start) & (fail_t <= end)
    fail_err = failed["error"].fillna("").to_numpy()[keep]
    fail_t = fail_t[keep]
    in_term = in_any(fail_t, term_spans)
    in_flap = in_any(fail_t, flap_spans) & ~in_term

    starts = np.array(sorted(term_start.values()))
    offsets = []
    for t in fail_t:
        before = starts[starts <= t + WATCH_SLACK]
        offsets.append(t - before[-1] if len(before) else np.nan)
    gaps = [left_service[p] - term_start[p] for p in term_start if p in left_service]
    row = {
        "run_id": meta["run_id"], "config": meta["config"], "workload": meta["workload"],
        "rep": meta["rep"], "failures": len(fail_t), "terminations": len(term_start),
        "after_termination": int(in_term.sum()), "during_readiness_drop": int(in_flap.sum()),
        "other": int((~in_term & ~in_flap).sum()),
        "term_window_coverage_pct": 100.0 * union_length(term_spans, start, end) / (end - start),
        "flap_coverage_pct": 100.0 * union_length(flap_spans, start, end) / (end - start),
        "readiness_drops": len(flap_spans),
        "endpoint_removal_delay_s_median": float(np.median(gaps)) if gaps else np.nan,
    }
    errs = req.loc[req["success"] == 0, "error"].fillna("").value_counts().to_dict()
    row["errors"] = ";".join(f"{k}:{v}" for k, v in errs.items())
    off = pd.DataFrame({"run_id": meta["run_id"], "config": meta["config"],
                        "workload": meta["workload"], "seconds_after_termination": offsets,
                        "error": fail_err})
    return row, off


def main() -> None:
    plan = json.loads((REPO / "experiment" / "plan.json").read_text(encoding="utf-8"))
    rows, offs = [], []
    for run in sorted(RAW.iterdir()):
        res = analyse_run(run, float(plan["duration_s"]))
        if res:
            rows.append(res[0])
            offs.append(res[1])
    if not rows:
        print("no runs with lifecycle watch logs yet")
        return
    df = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / "lifecycle.csv", index=False)
    pd.concat(offs).to_csv(OUT / "failure_offsets.csv", index=False)
    g = df.groupby("config")[["failures", "terminations", "after_termination",
                              "during_readiness_drop", "other"]].sum()
    print(g.to_string())
    f = df[df["failures"] > 0]
    if len(f):
        exp = (f["failures"] * f["term_window_coverage_pct"] / 100).sum()
        print(f"\nfailures after a termination began: {int(f['after_termination'].sum())} of "
              f"{int(f['failures'].sum())}; expected by chance {exp:.1f}")


if __name__ == "__main__":
    main()
