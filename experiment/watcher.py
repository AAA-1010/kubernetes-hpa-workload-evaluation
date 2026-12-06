"""Event-level record of pod lifecycle and Service endpoints during a run.

The 5 s cluster sampler (collector.py) cannot tell when exactly a pod was
asked to terminate or when it left the Service. This module keeps a
`kubectl get --watch` stream open for the whole run and writes every change
as one JSON line, stamped with the host clock when it arrived:

  pods_watch.jsonl       pod name, phase, Ready, deletionTimestamp, pod IP
  endpoints_watch.jsonl  per EndpointSlice: each endpoint's IP, pod and its
                         ready / serving / terminating conditions

Together with requests.csv this shows, for every failed request, whether a
pod was terminating at that moment and whether it was still listed as a
ready endpoint of the Service (analysis/lifecycle.py).
"""

import json
import subprocess
import threading
import time
from pathlib import Path

from common import log


def _pod_summary(obj: dict) -> dict:
    status = obj.get("status", {})
    conditions = status.get("conditions") or []
    return {
        "name": obj["metadata"]["name"],
        "uid": obj["metadata"].get("uid"),
        "phase": status.get("phase"),
        "ready": any(c["type"] == "Ready" and c["status"] == "True" for c in conditions),
        "deletion_ts": obj["metadata"].get("deletionTimestamp"),
        "pod_ip": status.get("podIP"),
        "containers": [
            {"name": c.get("name"), "ready": c.get("ready"),
             "state": next(iter(c.get("state") or {}), None)}
            for c in status.get("containerStatuses") or []
        ],
    }


def _slice_summary(obj: dict) -> dict:
    endpoints = []
    for ep in obj.get("endpoints") or []:
        cond = ep.get("conditions") or {}
        endpoints.append({
            "ips": ep.get("addresses") or [],
            "pod": (ep.get("targetRef") or {}).get("name"),
            "ready": cond.get("ready"),
            "serving": cond.get("serving"),
            "terminating": cond.get("terminating"),
        })
    return {"name": obj["metadata"]["name"], "endpoints": endpoints}


class Watcher(threading.Thread):
    """Runs one `kubectl get <resource> --watch` and logs each event."""

    def __init__(self, namespace: str, resource: str, out_path: Path, summarise,
                 selector: str = ""):
        super().__init__(daemon=True)
        self.cmd = ["kubectl", "get", resource, "-n", namespace, "--watch",
                    "--output-watch-events", "-o", "json",
                    *(["-l", selector] if selector else [])]
        self.out_path = out_path
        self.summarise = summarise
        self.proc = None
        self.events = 0
        self.errors = 0

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def run(self) -> None:
        decoder = json.JSONDecoder()
        buf = ""
        with open(self.out_path, "w", encoding="utf-8") as fh:
            try:
                self.proc = subprocess.Popen(self.cmd, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, text=True, bufsize=1)
            except Exception as exc:
                self.errors += 1
                log(f"watcher could not start ({' '.join(self.cmd)}): {exc}")
                return
            for line in self.proc.stdout:
                buf += line
                while True:
                    stripped = buf.lstrip()
                    if not stripped:
                        buf = ""
                        break
                    try:
                        event, end = decoder.raw_decode(stripped)
                    except json.JSONDecodeError:
                        buf = stripped
                        break  # object not complete yet
                    buf = stripped[end:]
                    try:
                        record = {"host_ts": round(time.time(), 3), "type": event.get("type"),
                                  **self.summarise(event.get("object") or {})}
                        fh.write(json.dumps(record) + "\n")
                        fh.flush()
                        self.events += 1
                    except Exception as exc:  # keep watching; count the bad event
                        self.errors += 1
                        log(f"watcher event skipped: {exc}")


def start_watchers(namespace: str, out_dir: Path) -> list[Watcher]:
    # Revision 4: only the scaled app (label app=web) and its Service "web";
    # for the CPU-bound app these are all pods and slices of the namespace.
    watchers = [
        Watcher(namespace, "pods", out_dir / "pods_watch.jsonl", _pod_summary, "app=web"),
        Watcher(namespace, "endpointslices", out_dir / "endpoints_watch.jsonl", _slice_summary,
                "kubernetes.io/service-name=web"),
    ]
    for w in watchers:
        w.start()
    return watchers


def stop_watchers(watchers: list[Watcher]) -> dict:
    for w in watchers:
        w.stop()
    for w in watchers:
        w.join(timeout=10)
    return {Path(w.out_path).stem: {"events": w.events, "errors": w.errors} for w in watchers}
