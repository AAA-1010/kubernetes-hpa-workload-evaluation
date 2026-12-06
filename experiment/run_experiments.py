"""Run the experiment matrix: every configuration x workload x repetition.

Runs are executed in a random order (fixed seed from plan.json) so that slow
drift of the laptop (temperature, background activity) does not line up with
one configuration. Before every run the namespace is deleted and re-created,
so each run starts from the same state. Finished runs are skipped when the
script is restarted, which makes long sessions resumable.

Usage:
  python experiment/run_experiments.py --dry-run         # show the run order
  python experiment/run_experiments.py --calibrate       # pilot: one pod, rising load
  python experiment/run_experiments.py                   # full matrix
  python experiment/run_experiments.py --only default:bursty --reps 1
  python experiment/run_experiments.py --revision --dry-run   # runs added in revision 1
  python experiment/run_experiments.py --batch revision2      # runs added in revision 2
"""

import argparse
import csv
import json
import os
import re
import random
import sys
import time
import urllib.request
import zlib
from pathlib import Path

from collector import Collector
from watcher import start_watchers, stop_watchers
from common import PLAN_PATH, RAW_DIR, REPO, kubectl_json, load_plan, log, require_tools, run

sys.path.insert(0, str(REPO / "workloads"))
from shapes import duration_s, users_at  # noqa: E402


def build_matrix(plan: dict, reps: int) -> list[tuple[str, str, int]]:
    workloads = [w for w in plan["workloads"] if w != "calibration"]
    configs = [c for c, cfg in plan["configs"].items() if not cfg.get("revision")]
    runs = [(c, w, r) for c in configs for w in workloads for r in range(1, reps + 1)]
    random.Random(plan["seed"]).shuffle(runs)
    return runs


def build_revision_matrix(plan: dict, key: str = "revision") -> list[tuple[str, str, int]]:
    """Runs of one added batch (plan.json "revision", "revision2", ...), shuffled together."""
    rev = plan[key]
    runs = [(c, w, r) for block in rev["blocks"] for c in block["configs"]
            for w in block["workloads"] for r in block["reps"]]
    random.Random(rev["seed"]).shuffle(runs)
    return runs


def wait_until(check, timeout: float, what: str, interval: float = 3) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if check():
            return
        time.sleep(interval)
    raise RuntimeError(f"timed out waiting for {what}")


def reset_environment(plan: dict, replicas: int, hpa_manifest: str | None,
                      base_manifest: str = "k8s/base/app.yaml", cfg: dict | None = None) -> None:
    ns = plan["namespace"]
    cfg = cfg or {}
    run(["kubectl", "delete", "namespace", ns, "--ignore-not-found", "--wait=true",
         "--timeout=240s"])
    if plan.get("testbed") == "aws":  # the predictive scaler's namespace (revision 2)
        run(["kubectl", "delete", "namespace", "hpa-ctl", "--ignore-not-found", "--wait=true",
             "--timeout=240s"])
    run(["kubectl", "apply", "-f", str(REPO / base_manifest)])
    # Testbed B (revision 2): image hpa-web:1.1 (same /work code, adds /io and
    # /mem) and per-configuration environment variables of the app. A
    # configuration may set its own app_image; null keeps the manifest's image
    # (revision 4: TeaStore).
    image = cfg["app_image"] if "app_image" in cfg else plan.get("app_image")
    if image and image != "hpa-web:1.0":
        run(["kubectl", "set", "image", "deployment/web", "-n", ns, f"web={image}"])
    rollout_s = cfg.get("rollout_timeout_s", 240)
    if cfg.get("wait_all"):
        # Revision 4 (TeaStore): every back-end service is available before
        # the WebUI is scaled to the configuration's starting size.
        run(["kubectl", "wait", "--for=condition=available", "deployment", "--all", "-n", ns,
             f"--timeout={rollout_s}s"], timeout=rollout_s + 60)
    if cfg.get("env"):
        run(["kubectl", "set", "env", "deployment/web", "-n", ns,
             *[f"{k}={v}" for k, v in cfg["env"].items()]])
    if cfg.get("resources"):  # e.g. a higher memory limit for the /mem workload
        r = cfg["resources"]
        run(["kubectl", "set", "resources", "deployment/web", "-n", ns,
             f"--requests={r['requests']}", f"--limits={r['limits']}"])
    for extra in cfg.get("extra_manifests", []):  # e.g. the predictive autoscaler
        run(["kubectl", "apply", "-f", str(REPO / extra)])
    if cfg.get("scaler_script"):
        run(["kubectl", "create", "configmap", "predictive-scaler", "-n", "hpa-ctl",
             f"--from-file=scaler.py={REPO / cfg['scaler_script']}"])
        if cfg.get("scaler_env"):  # revision 4: e.g. a longer forecast horizon
            run(["kubectl", "set", "env", "deployment/predictive-scaler", "-n", "hpa-ctl",
                 *[f"{k}={v}" for k, v in cfg["scaler_env"].items()]])
        run(["kubectl", "rollout", "status", "deployment/predictive-scaler", "-n", "hpa-ctl",
             "--timeout=240s"])
    run(["kubectl", "scale", "deployment", "web", "-n", ns, f"--replicas={replicas}"])
    run(["kubectl", "rollout", "status", "deployment/web", "-n", ns, f"--timeout={rollout_s}s"],
        timeout=rollout_s + 60)

    def metrics_ready():
        # Only the scaled app's pods (label app=web; for the CPU-bound app
        # these are all pods of the namespace).
        proc = run(["kubectl", "get", "--raw",
                    f"/apis/metrics.k8s.io/v1beta1/namespaces/{ns}/pods?labelSelector=app%3Dweb"],
                   check=False)
        return proc.returncode == 0 and len(json.loads(proc.stdout).get("items", [])) >= replicas

    wait_until(metrics_ready, 240, "pod metrics")

    if cfg.get("ready_url"):
        # Revision 4 (TeaStore): the home page is served through every worker
        # node, i.e. the WebUI reaches its back-end services.
        def page_ok():
            for host in plan["target_host"].split(","):
                try:
                    with urllib.request.urlopen(host.strip() + cfg["ready_url"], timeout=10) as r:
                        if r.status != 200:
                            return False
                except Exception:  # noqa: BLE001 - not ready yet
                    return False
            return True

        wait_until(page_ok, rollout_s, "the application's home page", interval=5)

    if cfg.get("warmup_workload"):
        # Revision 4 (TeaStore): the starting pods of the Java services get a
        # short, light load with the same visit mix (the plan's warm-up
        # workload), so that every run starts with compiled code and the image
        # service's start-up work done, as in a shop that has been running. Pods
        # the autoscaler adds during the run start cold, as they would in
        # production. Then the load stops, before the HPA is attached, and the
        # pods cool down for warmup_cool_s.
        wl = cfg["warmup_workload"]
        plan_in_container = "/work/" + PLAN_PATH.relative_to(REPO).as_posix()
        cmd = [
            "docker", "run", "--rm", "--name", f"warmup-{int(time.time())}",
            "--network", plan.get("docker_network", "kind"), "--cpus", str(plan["locust_cpus"]),
            "--mount", f"type=bind,source={REPO},target=/work",
            "-w", "/work/workloads",
            "-e", f"WORKLOAD={wl}", "-e", f"PLAN_PATH={plan_in_container}",
            "-e", f"ENDPOINT={cfg.get('endpoint', '/work')}",
            "-e", "REQUEST_LOG=/tmp/warmup.csv",
            "-e", f"TARGET_HOSTS={plan['target_host']}",
            plan["locust_image"],
            "-f", "/work/workloads/locustfile.py", "--headless",
            "--host", plan["target_host"].split(",")[0], "--only-summary", "--loglevel", "WARNING",
        ]
        proc = run(cmd, check=False, timeout=duration_s(wl, plan) + 300)
        if proc.returncode not in (0, 1):
            raise RuntimeError(f"warm-up load failed (exit {proc.returncode}): "
                               f"{(proc.stderr or proc.stdout or '')[-500:]}")
        time.sleep(cfg.get("warmup_cool_s", 60))

    if hpa_manifest:
        run(["kubectl", "apply", "-f", str(REPO / hpa_manifest)])

        def hpa_ready():
            status = kubectl_json(["get", "hpa", "web", "-n", ns]).get("status", {})
            return any(m.get("resource", {}).get("current", {}).get("averageUtilization")
                       is not None for m in status.get("currentMetrics") or [])

        wait_until(hpa_ready, 240, "HPA to read CPU metrics")
    time.sleep(plan["settle_s"])


def on_mains_power() -> bool:
    """True when the host runs on AC power (or has no battery information).

    A laptop on battery throttles its CPU and may sleep, which invalidates a
    run (see docs/pilot.md, pilot v2).
    """
    if sys.platform != "win32":
        return True
    import ctypes

    class PowerStatus(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

    status = PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return True
    return status.ACLineStatus != 0  # 0 = battery, 1 = AC, 255 = unknown


def prevent_idle_sleep() -> None:
    """Ask Windows not to idle-sleep while this process runs.

    Uses SetThreadExecutionState, the per-process request media players use;
    it changes no power settings and ends when the process exits. A closed lid
    or a manual Sleep still suspends the machine, which sampling_gap_s detects.
    """
    if sys.platform == "win32":
        import ctypes
        es_continuous, es_system_required = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(es_continuous | es_system_required)


def sampling_gap_s(cluster_csv: Path) -> float:
    """Largest interval between two cluster samples (detects host sleep)."""
    import csv
    with open(cluster_csv, encoding="utf-8") as fh:
        ts = [float(r["ts"]) for r in csv.DictReader(fh)]
    return max((b - a for a, b in zip(ts, ts[1:])), default=0.0)


def control_plane_restarts() -> dict:
    """Restart counts of the control-plane pods (the HPA runs in the controller manager)."""
    pods = kubectl_json(["get", "pods", "-n", "kube-system"])["items"]
    counts = {}
    for pod in pods:
        name = pod["metadata"]["name"]
        if any(k in name for k in ("controller-manager", "scheduler", "apiserver", "etcd",
                                   "metrics-server")):
            key = name.rsplit("-", 2)[0] if "metrics-server" in name else name
            counts[key] = sum(c.get("restartCount", 0)
                              for c in pod["status"].get("containerStatuses", []))
    return counts


def clock_offset_s(plan: dict) -> float:
    """Docker VM clock minus host clock, used to align the two time sources.

    On testbed B every machine synchronises with the Amazon Time Sync Service
    (chrony), so the offset is measured by the bootstrap script instead and 0
    is recorded here."""
    if plan.get("testbed") == "aws":
        return 0.0
    before = time.time()
    proc = run(["docker", "exec", f"{plan['cluster_name']}-control-plane", "date", "+%s.%N"])
    after = time.time()
    return float(proc.stdout.strip()) - (before + after) / 2


K6_LINE = re.compile(r"REQ,(\d+),(\d+),(\d+),([A-Za-z0-9_]+)")
K6_START = re.compile(r"START,(\d+)")


def k6_to_requests(text: str, out_dir: Path) -> tuple[str, int]:
    """Revision 4: turn k6's per-request lines into requests.csv (the columns of
    the other generators) and requests.csv.start; return the remaining output
    and the number of requests."""
    rows, rest = [], []
    for line in text.splitlines():
        m = K6_LINE.search(line)
        if m:
            start_ms, lat_ms, status, err = m.groups()
            ok = int(status) == 200 and err == "0"
            error = "" if ok else (f"k6_{err}" if err != "0" else f"HTTP{status}")
            rows.append((float(start_ms) / 1000.0, float(lat_ms), int(ok), int(status), error))
            continue
        m = K6_START.search(line)
        if m:
            (out_dir / "requests.csv.start").write_text(f"{int(m.group(1)) / 1000.0:.4f}\n",
                                                        encoding="utf-8")
            continue
        rest.append(line)
    rows.sort()
    with open(out_dir / "requests.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["start_ts", "latency_ms", "success", "status", "error"])
        for r in rows:
            w.writerow([f"{r[0]:.4f}", f"{r[1]:.2f}", r[2], r[3], r[4]])
    return "\n".join(rest), len(rows)


def run_one(plan: dict, config: str, workload: str, rep: int, order: int,
            replicas_override: int | None = None, batch: str = "main") -> bool:
    run_id = f"{config}__{workload}__r{rep}"
    out_dir = RAW_DIR / run_id
    if (out_dir / "done.json").exists():
        log(f"skip {run_id} (already done)")
        return True
    if not on_mains_power():
        log(f"run {order}: {run_id} - NOT started: laptop is on battery; plug in the charger")
        return False
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = plan["configs"][config]
    replicas = replicas_override or cfg["initial_replicas"]
    log(f"run {order}: {run_id} - resetting environment ({replicas} pods)")
    base = cfg.get("base", "k8s/base/app.yaml")
    reset_environment(plan, replicas, cfg["hpa"], base, cfg)

    offset = clock_offset_s(plan)
    restarts_before = control_plane_restarts()
    collector = Collector(plan["namespace"], out_dir / "cluster.csv", plan["sample_interval_s"])
    rel = out_dir.relative_to(REPO).as_posix()
    net = plan.get("docker_network", "kind")
    plan_in_container = "/work/" + PLAN_PATH.relative_to(REPO).as_posix()
    endpoint = cfg.get("endpoint", "/work")
    # Revision 4: extra generator settings (e.g. Poisson arrivals) and a seed
    # derived from the run's name, so that a repeated run sends the same times.
    gen_env = dict(cfg.get("generator_env", {}))
    if gen_env:
        gen_env.setdefault("ARRIVAL_SEED", str(zlib.crc32(f"{config}__{workload}__r{rep}".encode())))
    gen_flags = [x for k, v in gen_env.items() for x in ("-e", f"{k}={v}")]
    if cfg.get("generator") == "k6":
        # Revision 4: k6 sends the same per-second schedule (written here from
        # shapes.py) with its ramping-arrival-rate executor.
        rates = [users_at(workload, t, plan) for t in range(duration_s(workload, plan))]
        (out_dir / "schedule.json").write_text(json.dumps(rates), encoding="utf-8")
        cmd = [
            "docker", "run", "--rm", "--name", f"k6-{config}-{workload}-r{rep}",
            "--network", net, "--cpus", str(plan["locust_cpus"]),
            "--mount", f"type=bind,source={REPO},target=/work",
            "-e", f"SCHEDULE=/work/{rel}/schedule.json",
            "-e", f"ENDPOINT={endpoint}",
            "-e", f"TARGET_HOST={plan['target_host']}",
            *gen_flags,
            plan["k6_image"], "run", "--quiet", "--log-format", "raw",
            "/work/workloads/k6_openloop.js",
        ]
    elif cfg.get("generator") == "openloop":
        # Same image, network and CPU limit as Locust; only the loop differs.
        cmd = [
            "docker", "run", "--rm", "--name", f"openloop-{config}-{workload}-r{rep}",
            "--network", net, "--cpus", str(plan["locust_cpus"]),
            "--mount", f"type=bind,source={REPO},target=/work",
            "-w", "/work/workloads", "--entrypoint", "python",
            "-e", f"WORKLOAD={workload}",
            "-e", f"PLAN_PATH={plan_in_container}",
            "-e", f"ENDPOINT={endpoint}",
            "-e", f"REQUEST_LOG=/work/{rel}/requests.csv",
            "-e", f"TARGET_HOST={plan['target_host']}",
            *gen_flags,
            plan["locust_image"], "/work/workloads/openloop.py",
        ]
    else:
        cmd = [
            "docker", "run", "--rm", "--name", f"locust-{config}-{workload}-r{rep}",
            "--network", net, "--cpus", str(plan["locust_cpus"]),
            "--mount", f"type=bind,source={REPO},target=/work",
            "-w", "/work/workloads",
            "-e", f"WORKLOAD={workload}",
            "-e", f"PLAN_PATH={plan_in_container}",
            "-e", f"ENDPOINT={endpoint}",
            "-e", f"REQUEST_LOG=/work/{rel}/requests.csv",
            "-e", f"TARGET_HOSTS={plan['target_host']}",
            plan["locust_image"],
            "-f", "/work/workloads/locustfile.py", "--headless",
            "--host", plan["target_host"].split(",")[0], "--only-summary",
            "--csv", f"/work/{rel}/locust", "--loglevel", "WARNING",
        ]
    watchers = start_watchers(plan["namespace"], out_dir)
    collector.start()
    started = time.time()
    log(f"run {order}: {run_id} - load running for {duration_s(workload, plan)} s")
    proc = run(cmd, check=False, timeout=duration_s(workload, plan) + 300)
    finished = time.time()
    time.sleep(plan["sample_interval_s"] * 2)  # capture the state right after the load ends
    collector.stop()
    collector.join()
    watch_stats = stop_watchers(watchers)
    events = run(["kubectl", "get", "events", "-n", plan["namespace"], "-o", "json"],
                 check=False, timeout=30)
    (out_dir / "events.json").write_text(events.stdout or "{}", encoding="utf-8")
    if cfg.get("scaler_script"):
        scaler = run(["kubectl", "logs", "deployment/predictive-scaler", "-n", "hpa-ctl"],
                     check=False, timeout=30)
        (out_dir / "scaler_log.jsonl").write_text(scaler.stdout or "", encoding="utf-8")
    # Revision 2: the web container exactly as it ran (image, environment,
    # resources), so per-configuration settings can be verified from the data.
    try:
        c = kubectl_json(["get", "deployment", "web", "-n", plan["namespace"]])
        c = c["spec"]["template"]["spec"]["containers"][0]
        web_container = {k: c.get(k) for k in ("image", "env", "resources")}
    except Exception as exc:  # noqa: BLE001 - metadata only; the run itself is valid
        web_container = {"error": str(exc)}

    gen_out = (proc.stdout or "") + (proc.stderr or "")
    if cfg.get("generator") == "k6":
        gen_out, n_req = k6_to_requests(gen_out, out_dir)
        log(f"run {order}: k6 logged {n_req} requests")
    (out_dir / "locust_stdout.txt").write_text(gen_out, encoding="utf-8")
    meta = {
        "run_id": run_id, "config": config, "workload": workload, "rep": rep,
        "order": order, "initial_replicas": replicas, "hpa_manifest": cfg["hpa"],
        "base_manifest": base, "batch": batch,
        "generator": cfg.get("generator", "locust"), "endpoint": endpoint,
        "generator_env": gen_env, "scaler_env": cfg.get("scaler_env", {}),
        "cluster": os.environ.get("HPA_CLUSTER", "default"),
        "testbed": plan.get("testbed", "laptop"), "web_container": web_container,
        "watchers": watch_stats,
        "host_start": started, "host_end": finished, "docker_minus_host_s": offset,
        "locust_exit_code": proc.returncode, "collector_errors": collector.errors,
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    # Locust exits with 1 when some requests failed; that is a valid result.
    # Any other code means the load generator itself broke.
    ok = proc.returncode in (0, 1) and (out_dir / "requests.csv").exists()
    gap = sampling_gap_s(out_dir / "cluster.csv")
    restarts_after = control_plane_restarts()
    meta["max_sampling_gap_s"] = gap
    meta["on_mains_power_at_end"] = on_mains_power()
    meta["control_plane_restarts_before"] = restarts_before
    meta["control_plane_restarts_after"] = restarts_after
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    restarted = restarts_after != restarts_before
    if gap > 4 * plan["sample_interval_s"] or not meta["on_mains_power_at_end"] or restarted:
        # The host stalled, slept or lost mains power, or a control-plane
        # component restarted (pausing the HPA) during the run: discard it.
        ok = False
        log(f"run {order}: {run_id} - INVALID (sampling gap {gap:.0f} s, "
            f"mains power {meta['on_mains_power_at_end']}, control-plane restart "
            f"{restarted}); it will be re-run")
        invalid = RAW_DIR.parent / "invalid" / f"{run_id}__{int(started)}"
        invalid.parent.mkdir(parents=True, exist_ok=True)
        out_dir.rename(invalid)
        return False
    if ok:
        (out_dir / "done.json").write_text(json.dumps({"finished": finished}), encoding="utf-8")
        log(f"run {order}: {run_id} - done")
    else:
        log(f"run {order}: {run_id} - FAILED (exit {proc.returncode}); see locust_stdout.txt")
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="print the run order and exit")
    parser.add_argument("--calibrate", action="store_true",
                        help="pilot run: one fixed pod under step-wise increasing load")
    parser.add_argument("--only", action="append", default=[],
                        help="restrict to config:workload (repeatable)")
    parser.add_argument("--reps", type=int, help="override the number of repetitions")
    parser.add_argument("--revision", action="store_true",
                        help="run the runs added in revision 1 (plan.json \"revision\")")
    parser.add_argument("--batch", help="run an added batch by its plan.json key, e.g. revision2")
    parser.add_argument("--shard", help="i/n (revision 4): run only the repetitions r with "
                                        "r %% n == i, so that n clusters share a batch, each "
                                        "with every configuration and workload")
    args = parser.parse_args()

    plan = load_plan()
    prevent_idle_sleep()
    if args.calibrate:
        require_tools(["docker", "kubectl"])
        replicas = plan["workloads"]["calibration"]["replicas"]
        ok = run_one(plan, "fixed", "calibration", 1, 1, replicas_override=replicas)
        sys.exit(0 if ok else 1)

    key = args.batch or ("revision" if args.revision else None)
    batch = plan[key].get("batch", key) if key else "main"
    if key:
        runs = build_revision_matrix(plan, key)
    else:
        runs = build_matrix(plan, args.reps or plan["repetitions"])
    if args.only:
        wanted = {tuple(o.split(":")) for o in args.only}
        runs = [r for r in runs if (r[0], r[1]) in wanted]
    if args.shard:
        i, n = (int(x) for x in args.shard.split("/"))
        runs = [r for r in runs if r[2] % n == i]

    per_run = plan["duration_s"] + plan["settle_s"] + 90
    log(f"{len(runs)} runs planned, roughly {len(runs) * per_run / 3600:.1f} h in total")
    if args.dry_run:
        for i, (c, w, r) in enumerate(runs, 1):
            print(f"{i:2d}. {c:<10} {w:<9} rep {r}")
        return

    require_tools(["docker", "kubectl"])
    # Testbed B records its environment in infra/aws/testbed.py (no kind there).
    if key and plan.get("testbed") != "aws" and \
            not (REPO / "results" / f"environment_{batch}.json").exists():
        from setup_cluster import record_environment
        record_environment(plan, f"environment_{batch}.json")

    def attempt(i, c, w, r) -> bool:
        try:
            return run_one(plan, c, w, r, i, batch=batch)
        except Exception as exc:  # keep going; the run is retried below
            log(f"run {i}: {c}__{w}__r{r} - ERROR: {exc}")
            return False

    pending = [(i, c, w, r) for i, (c, w, r) in enumerate(runs, 1)]
    for round_no in range(1, 4):  # first pass plus up to two retries
        pending = [p for p in pending if not attempt(*p)]
        if not pending:
            break
        log(f"pass {round_no}: {len(pending)} run(s) to retry")
    failed = [f"{c}:{w}:r{r}" for _, c, w, r in pending]
    if failed:
        log("failed runs (re-run the script to retry them): " + ", ".join(failed))
        sys.exit(1)
    log("all runs complete")


if __name__ == "__main__":
    main()
