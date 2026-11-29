"""Forecast-based (predictive) autoscaler, added in revision 2 as a baseline.

It replaces the HPA for the `predictive` configuration. Every PERIOD_S
seconds (15 s, the HPA's sync period) it reads the CPU use of the `web` pods
from the Metrics API (the same input the HPA uses), smooths the total with
Holt's linear (double exponential) method, forecasts it HORIZON_S seconds
ahead, and sets the replica count so that the larger of the current and the
forecast CPU use would run at TARGET of the pods' CPU request:

    desired = ceil(max(U_now, U_forecast) / (TARGET * request))

Scale-down is damped as in the Balanced HPA: the scaler uses the highest
desired value of the last DOWN_WINDOW_S seconds and removes at most one pod
per DOWN_STEP_S seconds. Scale-up is not limited. Replicas stay between
MIN_REPLICAS and MAX_REPLICAS.

It is a simple, published forecasting controller (Holt, 1957), not a
production system; it uses only the Python standard library and the pod's
service-account token, and logs every decision as one JSON line.
"""

import json
import math
import os
import ssl
import time
import urllib.request

API = "https://kubernetes.default.svc"
SA = "/var/run/secrets/kubernetes.io/serviceaccount"
NS = os.environ.get("TARGET_NAMESPACE", "hpa-exp")
DEPLOY = os.environ.get("TARGET_DEPLOYMENT", "web")
PERIOD_S = float(os.environ.get("PERIOD_S", "15"))
HORIZON_S = float(os.environ.get("HORIZON_S", "30"))
TARGET = float(os.environ.get("TARGET", "0.65"))
REQUEST_M = float(os.environ.get("CPU_REQUEST_M", "250"))
ALPHA = float(os.environ.get("ALPHA", "0.5"))
BETA = float(os.environ.get("BETA", "0.3"))
MIN_REPLICAS = int(os.environ.get("MIN_REPLICAS", "2"))
MAX_REPLICAS = int(os.environ.get("MAX_REPLICAS", "10"))
DOWN_WINDOW_S = float(os.environ.get("DOWN_WINDOW_S", "120"))
DOWN_STEP_S = float(os.environ.get("DOWN_STEP_S", "30"))


def cpu_m(value: str) -> float:
    if value.endswith("n"):
        return int(value[:-1]) / 1e6
    if value.endswith("u"):
        return int(value[:-1]) / 1e3
    if value.endswith("m"):
        return float(value[:-1])
    return float(value) * 1000


class Api:
    def __init__(self) -> None:
        with open(f"{SA}/token", encoding="utf-8") as fh:
            self.token = fh.read().strip()
        self.ctx = ssl.create_default_context(cafile=f"{SA}/ca.crt")

    def call(self, path: str, method: str = "GET", body: dict | None = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(API + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        if body is not None:
            req.add_header("Content-Type", "application/merge-patch+json")
        with urllib.request.urlopen(req, context=self.ctx, timeout=10) as resp:
            return json.loads(resp.read())


def log(**fields) -> None:
    print(json.dumps({"ts": round(time.time(), 3), **fields}), flush=True)


def main() -> None:
    api = Api()
    level = trend = None
    history: list[tuple[float, int]] = []  # (time, desired) for the scale-down window
    last_down = 0.0
    steps = HORIZON_S / PERIOD_S
    log(event="start", target=TARGET, horizon_s=HORIZON_S, alpha=ALPHA, beta=BETA)
    while True:
        tick = time.time()
        try:
            pods = api.call(f"/apis/metrics.k8s.io/v1beta1/namespaces/{NS}/pods")["items"]
            web = [p for p in pods if p["metadata"]["name"].startswith(DEPLOY + "-")]
            usage = sum(cpu_m(c["usage"]["cpu"]) for p in web for c in p["containers"])
            scale = api.call(f"/apis/apps/v1/namespaces/{NS}/deployments/{DEPLOY}/scale")
            current = int(scale["spec"]["replicas"])
            if not web:
                raise RuntimeError("no pod metrics yet")
            if level is None:
                level, trend = usage, 0.0
            else:
                prev = level
                level = ALPHA * usage + (1 - ALPHA) * (level + trend)
                trend = BETA * (level - prev) + (1 - BETA) * trend
            forecast = max(0.0, level + steps * trend)
            raw = math.ceil(max(usage, forecast) / (TARGET * REQUEST_M))
            raw = min(MAX_REPLICAS, max(MIN_REPLICAS, raw))
            history = [(t, d) for t, d in history if tick - t <= DOWN_WINDOW_S] + [(tick, raw)]
            desired = max(d for _, d in history)
            if desired < current:
                if tick - last_down >= DOWN_STEP_S:
                    desired, last_down = current - 1, tick
                else:
                    desired = current
            if desired != current:
                api.call(f"/apis/apps/v1/namespaces/{NS}/deployments/{DEPLOY}/scale",
                         method="PATCH", body={"spec": {"replicas": desired}})
            log(event="tick", usage_m=round(usage, 1), pods_with_metrics=len(web),
                forecast_m=round(forecast, 1), raw=raw, current=current, desired=desired)
        except Exception as exc:  # keep running; the next tick retries
            log(event="error", error=f"{type(exc).__name__}: {exc}")
        time.sleep(max(0.0, PERIOD_S - (time.time() - tick)))


if __name__ == "__main__":
    main()
