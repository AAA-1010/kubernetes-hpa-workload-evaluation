"""Locust load generator for the HPA experiments.

Environment variables (set by experiment/run_experiments.py):
  WORKLOAD     steady | bursty | periodic
  PLAN_PATH    path to experiment/plan.json
  REQUEST_LOG  CSV file that receives one row per request
  TARGET_HOSTS optional comma-separated base URLs (testbed B: one per worker
               node); each request goes to a randomly chosen one. Unset or a
               single URL: every request goes to Locust's --host, as on the
               laptop.

Every request is logged individually (start time, latency, success), so
percentiles and SLA violations are computed from raw data rather than from
Locust's aggregated statistics.
"""

import csv
import json
import os
import random
import threading
import time

from locust import HttpUser, LoadTestShape, constant_throughput, events, task

from shapes import duration_s, spawn_rate, users_at

WORKLOAD = os.environ.get("WORKLOAD", "steady")
with open(os.environ.get("PLAN_PATH", "experiment/plan.json"), encoding="utf-8") as fh:
    PLAN = json.load(fh)
DURATION = duration_s(WORKLOAD, PLAN)
ENDPOINT = os.environ.get("ENDPOINT", "/work")  # /io or /mem on testbed B (revision 2);
# "teastore": the TeaStore visit below (revision 4)
TARGETS = [h.strip().rstrip("/") for h in os.environ.get("TARGET_HOSTS", "").split(",") if h.strip()]

_log_lock = threading.Lock()
_log_file = None
_log_writer = None


@events.test_start.add_listener
def _open_log(environment, **_kwargs):
    global _log_file, _log_writer
    path = os.environ.get("REQUEST_LOG", "requests.csv")
    # Load-generator clock at test start; t = 0 for all time series of the run.
    with open(path + ".start", "w", encoding="utf-8") as marker:
        marker.write(f"{time.time():.4f}\n")
    _log_file = open(path, "w", newline="", encoding="utf-8")
    _log_writer = csv.writer(_log_file)
    _log_writer.writerow(["start_ts", "latency_ms", "success", "status", "error"])


@events.request.add_listener
def _log_request(response_time, exception, response=None, start_time=None, **_kwargs):
    if _log_writer is None:
        return
    status = getattr(response, "status_code", 0) if response is not None else 0
    start = start_time if start_time is not None else time.time() - response_time / 1000.0
    error = "" if exception is None else type(exception).__name__
    with _log_lock:
        _log_writer.writerow(
            [f"{start:.4f}", f"{response_time:.2f}", int(exception is None), status, error]
        )


@events.test_stop.add_listener
def _close_log(environment, **_kwargs):
    global _log_file, _log_writer
    with _log_lock:
        if _log_file is not None:
            _log_file.flush()
            _log_file.close()
        _log_file, _log_writer = None, None


TEASTORE = ENDPOINT == "teastore"  # revision 4: the TeaStore application
TS = "/tools.descartes.teastore.webui"


def teastore_session(rng: random.Random):
    """One visit of TeaStore's own Locust example (examples/locust/locustfile.py
    in the TeaStore repository): home page, log in as a random user, browse
    1-4 times (category page, product page, add the product to the cart), buy
    with a probability of one half, profile page, log out. Yields (method,
    path, query parameters, page name); a user sends one page action per
    second, so the number of users is still the request rate."""
    yield "GET", "/", None, "home"
    yield "GET", "/login", None, "login"
    yield "POST", "/loginAction", {"username": rng.randint(1, 99), "password": "password"}, "loginAction"
    for _ in range(1, rng.randint(2, 5)):
        yield "GET", "/category", {"page": rng.randint(1, 5), "category": rng.randint(2, 6)}, "category"
        product = rng.randint(7, 506)
        yield "GET", "/product", {"id": product}, "product"
        yield "POST", "/cartAction", {"addToCart": "", "productid": product}, "addToCart"
    if rng.choice([True, False]):
        yield "POST", "/cartAction", {
            "firstname": "User", "lastname": "User", "adress1": "Road", "adress2": "City",
            "cardtype": "volvo", "cardnumber": "314159265359", "expirydate": "12/2050",
            "confirm": "Confirm"}, "buy"
    yield "GET", "/profile", None, "profile"
    yield "POST", "/loginAction", {"logout": ""}, "logout"


class WebUser(HttpUser):
    wait_time = constant_throughput(1)

    def on_start(self):
        if TEASTORE:
            # TeaStore keeps the session in a cookie, so any WebUI pod can serve
            # any request; a user stays on one worker node's address because
            # cookies are kept per host.
            self.rng = random.Random()
            self.base = random.choice(TARGETS) if TARGETS else ""
            # Each user joins its first visit at a random step, so that users
            # started together (at the start of a run or of a burst) do not
            # all log in, browse and log out in step.
            first = list(teastore_session(self.rng))
            self.visit = iter(first[self.rng.randrange(len(first)):])

    def teastore_step(self):
        try:
            method, path, params, name = next(self.visit)
        except StopIteration:  # visit complete: a new visit with fresh cookies
            self.client.cookies.clear()
            self.visit = teastore_session(self.rng)
            method, path, params, name = next(self.visit)
        # Locust's own statistics (locust_stats.csv) are kept per page.
        self.client.request(method, self.base + TS + path, params=params, name=name,
                            headers={"Connection": "close"}, timeout=10)

    @task
    def work(self):
        if TEASTORE:
            self.teastore_step()
            return
        # "Connection: close" makes every request open a new TCP connection,
        # so kube-proxy spreads requests across all ready pods, including pods
        # added by the autoscaler during the run. With keep-alive, users would
        # stay pinned to the pods that existed when they connected.
        if len(TARGETS) > 1:
            url = random.choice(TARGETS) + ENDPOINT
        else:
            url = ENDPOINT
        self.client.get(url, name=ENDPOINT, headers={"Connection": "close"}, timeout=10)


class WorkloadShape(LoadTestShape):
    def tick(self):
        t = self.get_run_time()
        if t >= DURATION:
            return None
        return users_at(WORKLOAD, t, PLAN), spawn_rate(WORKLOAD)
