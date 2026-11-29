"""CPU-bound test web service used as the system under test.

Each request to /work performs a fixed number of SHA-256 rounds, so the CPU
cost per request is deterministic and the load on a pod grows linearly with
the request rate. This makes CPU-based autoscaling behaviour easy to observe.

Added in revision 2 (image hpa-web:1.1; /work is unchanged):
  /io   waits IO_MS milliseconds (a stand-in for a call to a database or
        another service) and does a little CPU work, so a pod is limited by
        its 8 worker threads rather than by CPU;
  /mem  allocates, touches and copies a MEM_MB-megabyte buffer, so each
        request costs memory bandwidth and raises the pod's memory use;
  STARTUP_DELAY_S  delays start-up (a slow-starting application): each
        worker process waits this long before it serves its first request.
"""

import hashlib
import os
import socket
import time

from flask import Flask, jsonify, request

app = Flask(__name__)

DEFAULT_ROUNDS = int(os.environ.get("WORK_ROUNDS", "10000"))
MAX_ROUNDS = 1_000_000
POD_NAME = socket.gethostname()
IO_MS = float(os.environ.get("IO_MS", "100"))
IO_ROUNDS = int(os.environ.get("IO_ROUNDS", "1000"))
MEM_MB = int(os.environ.get("MEM_MB", "8"))

# Slow-starting application: the worker imports this module before it can
# answer the readiness probe, so the pod stays unready for this long.
time.sleep(float(os.environ.get("STARTUP_DELAY_S", "0")))


@app.get("/healthz")
def healthz():
    return "ok", 200


@app.get("/work")
def work():
    raw = request.args.get("rounds", str(DEFAULT_ROUNDS))
    try:
        rounds = int(raw)
    except ValueError:
        return jsonify(error="rounds must be an integer"), 400
    if rounds < 1 or rounds > MAX_ROUNDS:
        return jsonify(error=f"rounds must be between 1 and {MAX_ROUNDS}"), 400

    start = time.perf_counter()
    digest = b"hpa-experiment"
    for _ in range(rounds):
        digest = hashlib.sha256(digest).digest()
    service_ms = (time.perf_counter() - start) * 1000.0

    return jsonify(
        pod=POD_NAME,
        rounds=rounds,
        digest=digest.hex()[:16],
        service_ms=round(service_ms, 3),
    )


def _sha_rounds(rounds: int) -> bytes:
    digest = b"hpa-experiment"
    for _ in range(rounds):
        digest = hashlib.sha256(digest).digest()
    return digest


@app.get("/io")
def io():
    start = time.perf_counter()
    time.sleep(IO_MS / 1000.0)
    digest = _sha_rounds(IO_ROUNDS)
    return jsonify(pod=POD_NAME, io_ms=IO_MS, digest=digest.hex()[:16],
                   service_ms=round((time.perf_counter() - start) * 1000.0, 3))


@app.get("/mem")
def mem():
    start = time.perf_counter()
    size = MEM_MB << 20
    buf = bytearray(size)                 # allocate (zero-filled)
    for offset in range(0, size, 4096):   # touch every page
        buf[offset] = offset & 0xFF
    copy = bytes(buf)                     # full copy: memory bandwidth
    digest = hashlib.sha256(copy[: 1 << 20]).digest()
    return jsonify(pod=POD_NAME, mem_mb=MEM_MB, digest=digest.hex()[:16],
                   service_ms=round((time.perf_counter() - start) * 1000.0, 3))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
