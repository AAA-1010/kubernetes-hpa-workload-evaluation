"""Open-loop load generator (added in revision 1).

Locust users wait for each response before they send the next request, so
when responses slow down the offered load falls (a closed loop). This script
instead sends requests at fixed times that depend only on the workload
schedule: in second s it sends users_at(s) requests, evenly spaced, whether
or not earlier requests have finished. The schedule, the request
(GET /work with "Connection: close") and the 10 s timeout are the same as in
locustfile.py, and it runs in the same container image with the same CPU
limit, so the two generators differ only in the loop.

Environment variables (set by experiment/run_experiments.py):
  WORKLOAD     steady | bursty | periodic
  PLAN_PATH    path to experiment/plan.json
  REQUEST_LOG  CSV file that receives one row per request
  TARGET_HOST  e.g. http://hpa-exp-control-plane:30080; on testbed B a
               comma-separated list (one URL per worker node), used in turn
  DURATION_S   optional override of the run length (smoke tests only)

Output: the same requests.csv columns as the Locust runs, plus sched_lag_ms
(how late a request left compared with its scheduled time; large values
would mean the generator itself could not keep up).
"""

import csv
import http.client
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from shapes import duration_s, users_at

TIMEOUT_S = 10
MAX_IN_FLIGHT = 1500  # > peak rate x timeout (120 x 10), so the pool never throttles


def main() -> int:
    workload = os.environ.get("WORKLOAD", "steady")
    with open(os.environ.get("PLAN_PATH", "experiment/plan.json"), encoding="utf-8") as fh:
        plan = json.load(fh)
    targets = [urlparse(u.strip()) for u in
               os.environ.get("TARGET_HOST", plan["target_host"]).split(",") if u.strip()]
    endpoints = [(u.hostname, u.port or 80) for u in targets]
    path = os.environ.get("ENDPOINT", "/work")  # /io or /mem on testbed B (revision 2)
    duration = int(os.environ.get("DURATION_S") or duration_s(workload, plan))
    log_path = os.environ.get("REQUEST_LOG", "requests.csv")

    lock = threading.Lock()
    rows = []
    in_flight = threading.BoundedSemaphore(MAX_IN_FLIGHT)
    throttled = 0

    def send(scheduled: float, endpoint: tuple) -> None:
        host, port = endpoint
        start = time.time()
        status, error = 0, ""
        try:
            conn = http.client.HTTPConnection(host, port, timeout=TIMEOUT_S)
            try:
                conn.request("GET", path, headers={"Connection": "close"})
                resp = conn.getresponse()
                resp.read()
                status = resp.status
            finally:
                conn.close()
        except Exception as exc:  # recorded as a failed request, like Locust does
            error = type(exc).__name__
        latency_ms = (time.time() - start) * 1000.0
        ok = int(error == "" and status == 200)
        if not ok and not error:
            error = f"HTTP{status}"
        with lock:
            rows.append((f"{start:.4f}", f"{latency_ms:.2f}", ok, status, error,
                         f"{(start - scheduled) * 1000.0:.2f}"))
        in_flight.release()

    with open(log_path + ".start", "w", encoding="utf-8") as marker:
        t0 = time.time()
        marker.write(f"{t0:.4f}\n")

    pool = ThreadPoolExecutor(max_workers=MAX_IN_FLIGHT)
    sent = 0
    for second in range(duration):
        rate = users_at(workload, second, plan)
        for k in range(rate):
            scheduled = t0 + second + k / rate
            delay = scheduled - time.time()
            if delay > 0:
                time.sleep(delay)
            if not in_flight.acquire(blocking=False):
                throttled += 1
                in_flight.acquire()
            pool.submit(send, scheduled, endpoints[sent % len(endpoints)])
            sent += 1
    pool.shutdown(wait=True)

    with open(log_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["start_ts", "latency_ms", "success", "status", "error", "sched_lag_ms"])
        writer.writerows(sorted(rows, key=lambda r: float(r[0])))
    failed = sum(1 for r in rows if r[2] == 0)
    print(f"open-loop {workload}: {len(rows)} requests, {failed} failed, "
          f"{throttled} waited for a free slot", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
