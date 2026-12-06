"""Workload patterns (number of concurrent Locust users over time).

Each user sends at most one request per second (constant throughput), so the
number of users is also the target request rate in requests per second while
the service keeps up. The same functions are used by the load generator and by
the analysis scripts, so the plotted schedule is exactly the one that was run.
"""

import csv
import math
from functools import lru_cache
from pathlib import Path

TRACE_DIR = Path(__file__).resolve().parent / "traces"


@lru_cache(maxsize=None)
def _trace(name: str) -> tuple:
    """Per-second user counts of a trace-driven workload (revision 2).

    The file holds one row per second with a column `users`, already scaled to
    the plan's base-peak range by workloads/make_trace.py."""
    with open(TRACE_DIR / name, encoding="utf-8") as fh:
        return tuple(int(r["users"]) for r in csv.DictReader(fh))


def users_at(workload: str, t: float, plan: dict) -> int:
    """Return the target number of users at second t of a run."""
    spec = plan["workloads"][workload]
    # Revision 4: a workload may set its own user counts (e.g. the same pattern
    # at a higher load); otherwise the plan's counts apply.
    users = spec.get("users", plan["users"])
    base, peak, steady = users["base"], users["peak"], users["steady"]
    # Revision 2: a workload may reuse another's pattern with its own
    # parameters ("like"), e.g. a 60-minute periodic run.
    kind = spec.get("like", workload)

    if kind == "steady":
        return steady
    if kind == "trace":
        series = _trace(spec["file"])
        return series[min(int(t), len(series) - 1)]
    if kind == "bursty":
        for start, end in spec["bursts_s"]:
            if start <= t < end:
                return peak
        return base
    if kind == "periodic":
        period = spec["period_s"]
        # Raised cosine: starts at base, reaches peak at mid-period.
        level = (1 - math.cos(2 * math.pi * t / period)) / 2
        return int(round(base + (peak - base) * level))
    if kind == "calibration":
        # Pilot only: user count rises in equal steps to find one pod's capacity.
        steps = spec["steps_users"]
        index = min(int(t // spec["step_s"]), len(steps) - 1)
        return steps[index]
    raise ValueError(f"unknown workload: {workload}")


def duration_s(workload: str, plan: dict) -> int:
    """Length of a run in seconds."""
    spec = plan["workloads"].get(workload, {})
    if workload == "calibration" or spec.get("like") == "calibration":
        spec = plan["workloads"][workload]
        return len(spec["steps_users"]) * spec["step_s"]
    return int(plan["workloads"].get(workload, {}).get("duration_s", plan["duration_s"]))


def spawn_rate(workload: str) -> float:
    """Users started (or stopped) per second when the target changes."""
    # Bursts are meant to be sharp; the other patterns change gradually.
    # Revision-2 workloads named "<pattern>-..." use their pattern's rate;
    # trace-driven workloads change at most second by second.
    rates = {"steady": 10.0, "bursty": 100.0, "periodic": 20.0, "calibration": 20.0}
    return rates.get(workload, rates.get(workload.split("-")[0], 100.0))
