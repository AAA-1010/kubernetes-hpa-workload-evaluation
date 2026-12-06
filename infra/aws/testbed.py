"""Drive testbed B (revision 2) from the operator's laptop.

  python infra/aws/testbed.py keys                 # SSH key for the testbed (once)
  python infra/aws/testbed.py apply                # terraform apply (5 VMs)
  python infra/aws/testbed.py bootstrap --ref <git-ref>
                                                   # Kubernetes, images, runner
  python infra/aws/testbed.py run <batch>          # start a batch on the load VM
  python infra/aws/testbed.py queue --ref <git-ref> <batch> ...
                                                   # run batches in a row, unattended
  python infra/aws/testbed.py status               # progress of the running batch
  python infra/aws/testbed.py fetch                # copy results/testbed_b back
  python infra/aws/testbed.py stop | start         # stop/start the VMs (no compute cost)
  python infra/aws/testbed.py destroy              # terraform destroy

The experiment itself runs on the load VM (a fresh clone of the public
repository), so the laptop is not involved while runs are in progress and
its connection may drop. Uses the AWS profile `cloudscale-tf` (temporary
credentials from `aws login`, see infra/aws/README.md).
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TF = REPO / "infra" / "aws" / "terraform"
BOOT = REPO / "infra" / "aws" / "bootstrap"
KEY = Path.home() / ".ssh" / "hpa_eval_ed25519"
KNOWN = REPO / "infra" / "aws" / ".known_hosts"
REMOTE_REPO = "/home/ubuntu/hpa"
GIT_URL = "https://github.com/AAA-1010/kubernetes-hpa-workload-evaluation.git"
PROFILE = os.environ.get("HPA_AWS_PROFILE", "cloudscale-tf")
# Revision 4: several clusters at once, one Terraform workspace each
# (TF_WORKSPACE, read by Terraform itself; "default" is the first cluster).
CLUSTER = os.environ.get("TF_WORKSPACE", "default")
INSTANCE_TYPE = os.environ.get("HPA_INSTANCE_TYPE", "")
# Revision 4: a cluster on another Kubernetes release (default: the plan's).
K8S_VERSION = os.environ.get("HPA_K8S_VERSION", "")
CTR = "sudo ctr -n k8s.io images"  # containerd's own client (crictl is not installed)
WORKERS = ["worker-1", "worker-2", "worker-3"]


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def sh(cmd: list[str], check: bool = True, capture: bool = False, input_bytes: bytes | None = None,
       cwd: Path | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=cwd, input=input_bytes, capture_output=capture, timeout=timeout)
    if check and proc.returncode != 0:
        err = (proc.stderr or b"").decode(errors="replace") if capture else ""
        raise RuntimeError(f"failed ({proc.returncode}): {' '.join(cmd)}\n{err}")
    return proc


def plan_aws() -> dict:
    return json.loads((REPO / "experiment" / "plan_aws.json").read_text(encoding="utf-8"))


def ips() -> dict:
    out = sh(["terraform", "output", "-json", "public_ips"], capture=True, cwd=TF).stdout
    return json.loads(out)


def ssh_base(host: str) -> list[str]:
    return ["ssh", "-i", str(KEY), "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={KNOWN}", "-o", "ServerAliveInterval=30",
            "-o", "ConnectTimeout=15", f"ubuntu@{host}"]


def ssh(host: str, command: str, check: bool = True, capture: bool = False,
        input_bytes: bytes | None = None, timeout: float | None = None):
    return sh(ssh_base(host) + [command], check=check, capture=capture,
              input_bytes=input_bytes, timeout=timeout)


def put(host: str, local: Path, remote: str) -> None:
    data = local.read_bytes()
    if local.suffix == ".sh":  # never send Windows line endings to bash
        data = data.replace(b"\r\n", b"\n")
    ssh(host, f"cat > {remote}", input_bytes=data)


def cmd_keys(_args) -> None:
    if KEY.exists():
        log(f"key exists: {KEY}")
        return
    KEY.parent.mkdir(parents=True, exist_ok=True)
    sh(["ssh-keygen", "-t", "ed25519", "-N", "", "-C", "hpa-eval-testbed", "-f", str(KEY)])
    log(f"created {KEY} (private key stays on this laptop)")


def cmd_apply(_args) -> None:
    my_ip = urllib.request.urlopen("https://checkip.amazonaws.com", timeout=10).read().decode().strip()
    sh(["terraform", "init", "-input=false"], cwd=TF)
    sh(["terraform", "apply", "-input=false", "-auto-approve",
        f"-var=admin_cidr={my_ip}/32", f"-var=aws_profile={PROFILE}",
        f"-var=public_key_path={KEY}.pub",
        *([f"-var=instance_type={INSTANCE_TYPE}"] if INSTANCE_TYPE else [])], cwd=TF)
    log(f"instances: {ips()}")


def wait_ssh(hosts: dict) -> None:
    for name, ip in hosts.items():
        for _ in range(60):
            if ssh(ip, "true", check=False, capture=True, timeout=30).returncode == 0:
                break
            time.sleep(5)
        else:
            raise RuntimeError(f"no SSH to {name} ({ip})")
    log("all machines reachable over SSH")


def cmd_bootstrap(args) -> None:
    plan = plan_aws()
    hosts = ips()
    wait_ssh(hosts)
    k8s = K8S_VERSION or plan["k8s_version"]

    def prepare(item):
        name, ip = item
        role = "load" if name == "load" else ("cp" if name == "cp" else "worker")
        put(ip, BOOT / "node.sh", "/tmp/node.sh")
        out = ssh(ip, f"sudo bash /tmp/node.sh {k8s} {role} > /tmp/node.log 2>&1; tail -1 /tmp/node.log",
                  capture=True, timeout=1800)
        return f"{name}: {out.stdout.decode().strip()}"

    with ThreadPoolExecutor(len(hosts)) as pool:
        for line in pool.map(prepare, hosts.items()):
            log(line)

    cp = hosts["cp"]
    put(cp, BOOT / "control_plane.sh", "/tmp/control_plane.sh")
    ssh(cp, f"sudo bash /tmp/control_plane.sh {k8s} {plan['metrics_server_version']} "
            f"{plan['flannel_version']} > /tmp/cp.log 2>&1; tail -1 /tmp/cp.log", timeout=1200)
    join = ssh(cp, "cat /home/ubuntu/join.sh", capture=True).stdout.decode().strip()
    for w in WORKERS:
        ssh(hosts[w], f"[ -f /etc/kubernetes/kubelet.conf ] || sudo {join}", timeout=600)
    kubeconfig = ssh(cp, "cat /home/ubuntu/.kube/config", capture=True).stdout
    load = hosts["load"]
    ssh(load, "mkdir -p /home/ubuntu/.kube && cat > /home/ubuntu/.kube/config && chmod 600 /home/ubuntu/.kube/config",
        input_bytes=kubeconfig)
    for _ in range(60):
        out = ssh(load, "kubectl get nodes --no-headers", check=False, capture=True).stdout.decode()
        if out.count(" Ready ") == 4:
            break
        time.sleep(10)
    else:
        raise RuntimeError("nodes did not become Ready:\n" + out)
    log("cluster: 4 nodes Ready")

    # Fresh clone of the public repository at the given ref on the load VM.
    ssh(load, f"[ -d {REMOTE_REPO} ] || git clone -q {GIT_URL} {REMOTE_REPO}; "
              f"cd {REMOTE_REPO} && git fetch -q origin && git checkout -q {args.ref} && git log -1 --format=%H")
    # Images: hpa-web:1.0 exactly as on the laptop (saved there), hpa-web:1.1
    # built on the load VM from the clone on top of 1.0 (app/Dockerfile.r2, only
    # app.py differs); both imported into every worker.
    img10 = REPO / "infra" / "aws" / ".hpa-web-1.0.tar"
    if not img10.exists():
        sh(["docker", "save", "-o", str(img10), "hpa-web:1.0"])
    put(load, img10, "/tmp/hpa-web-1.0.tar")
    ssh(load, f"docker load -i /tmp/hpa-web-1.0.tar && cd {REMOTE_REPO}/app && "
              f"docker build -q -t hpa-web:1.1 -f Dockerfile.r2 . && docker save -o /tmp/hpa-web-1.1.tar hpa-web:1.1 && "
              f"docker pull -q {plan['locust_image']}", timeout=1800)
    # Serve the tarballs inside the VPC for the workers (security group: VPC only).
    ssh(load, "cd /tmp && (nohup python3 -m http.server 8000 --bind 10.42.1.20 >/tmp/http.log 2>&1 &) ; sleep 1")
    for w in WORKERS:
        for tag in ("1.0", "1.1"):
            ssh(hosts[w], f"curl -sf http://10.42.1.20:8000/hpa-web-{tag}.tar | sudo ctr -n k8s.io images import -",
                timeout=600)
    ssh(load, "pkill -f 'http[.]server 8000' || true")  # [.] keeps pkill from matching this shell
    if args.prepull:
        # Revision 4: pull a manifest's public images (e.g. TeaStore) onto every
        # worker once, so that no run waits for a download.
        import re
        images = sorted(set(re.findall(r"image:\s*(\S+)", (REPO / args.prepull).read_text())))
        for w in WORKERS:
            for img in images:
                ref = img if "." in img.split("/")[0] else f"docker.io/{img}"
                ssh(hosts[w], f"{CTR} pull {ref} > /dev/null", timeout=900)
        log(f"pulled {len(images)} images onto the workers")
    record_environment(hosts, plan)
    log("bootstrap complete")


def record_environment(hosts: dict, plan: dict) -> None:
    load = hosts["load"]
    q = lambda h, c: ssh(h, c, capture=True, check=False).stdout.decode().strip()  # noqa: E731
    env = {
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "testbed": "aws",
        "region": "ap-south-1", "availability_zone": "ap-south-1a",
        "instance_type": q(load, "curl -s -H \"X-aws-ec2-metadata-token: $(curl -s -X PUT "
                                 "http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')\" "
                                 "http://169.254.169.254/latest/meta-data/instance-type"),
        "ami": sh(["terraform", "output", "-raw", "ami"], capture=True, cwd=TF).stdout.decode().strip(),
        "kernel": q(load, "uname -r"),
        "os": q(load, ". /etc/os-release && echo $PRETTY_NAME"),
        "nodes": json.loads(q(load, "kubectl get nodes -o json") or "{}").get("items", []) and [
            {"name": n["metadata"]["name"], "kubelet": n["status"]["nodeInfo"]["kubeletVersion"],
             "runtime": n["status"]["nodeInfo"]["containerRuntimeVersion"],
             "allocatable_cpu": n["status"]["allocatable"]["cpu"],
             "allocatable_memory": n["status"]["allocatable"]["memory"]}
            for n in json.loads(q(load, "kubectl get nodes -o json"))["items"]],
        "flannel": plan["flannel_version"], "metrics_server": plan["metrics_server_version"],
        "docker_load_vm": q(load, "docker version --format '{{.Server.Version}}'"),
        "locust_image": plan["locust_image"],
        "app_images": q(load, "docker images --digests --format '{{.Repository}}:{{.Tag}} {{.ID}}' hpa-web"),
        # Revision 4: public images on a worker (e.g. TeaStore), with digests.
        "worker_public_images": q(hosts[WORKERS[0]], f"{CTR} ls | grep '^docker.io/' "
                                                     "| awk '{print $1, $3}'"),
        "git_commit": q(load, f"cd {REMOTE_REPO} && git log -1 --format=%H"),
        "clock": {name: q(ip, "chronyc tracking | grep -E 'Reference ID|System time'")
                  for name, ip in hosts.items()},
    }
    env["cluster"] = CLUSTER
    name = "environment.json" if CLUSTER == "default" else f"environment_{CLUSTER}.json"
    out = REPO / "results" / "testbed_b" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(env, indent=2), encoding="utf-8")
    ssh(load, f"mkdir -p {REMOTE_REPO}/results/testbed_b && cat > {REMOTE_REPO}/results/testbed_b/environment.json",
        input_bytes=out.read_bytes())
    log(f"environment recorded in {out.relative_to(REPO)}")


def cmd_run(args) -> None:
    load = ips()["load"]
    log_file = f"results/testbed_b/run_log_{args.batch}.txt"
    ssh(load, f"cd {REMOTE_REPO} && mkdir -p results/testbed_b && "
              f"(HPA_PLAN=experiment/plan_aws.json HPA_RAW=results/testbed_b/raw "
              f"nohup python3 -u experiment/run_experiments.py --batch {args.batch} "
              f">> {log_file} 2>&1 &)")
    log(f"started {args.batch}; log: {log_file} on the load VM")


def cmd_queue(args) -> None:
    """Run several batches one after another on the load VM, unattended.

    Waits until no runner is active, checks out --ref, then runs the batches in
    the given order; the commit of each batch is written next to its log.
    With --after-queue it first waits until the queue already running has
    written "queue finished", so a running queue is never disturbed. Each call
    writes its own script, so a running script is never overwritten."""
    load = ips()["load"]
    wait_queue = []
    if args.after_queue:
        out = ssh(load, "grep -c 'queue finished' /home/ubuntu/queue.log 2>/dev/null || true",
                  capture=True, check=False).stdout.decode().split()
        target = (int(out[-1]) if out else 0) + 1
        wait_queue = [f"until [ \"$(grep -c 'queue finished' /home/ubuntu/queue.log)\" -ge {target} ]; "
                      "do sleep 60; done"]
    name = f"/home/ubuntu/queue_{time.strftime('%Y%m%d%H%M%S')}.sh"
    script = "\n".join([
        "set -u",
        f"cd {REMOTE_REPO}",
        *wait_queue,
        "while pgrep -f '[r]un_experiments.py' >/dev/null; do sleep 60; done",
        # A plain checkout refuses when the new commit adds result files that
        # this VM already holds untracked (runs fetched and committed from
        # here); those are the same files, so the checkout is then forced.
        f"git fetch -q origin && (git checkout -q {args.ref} || git checkout -q -f {args.ref}) || exit 1",
        f"for b in {' '.join(args.batches)}; do",
        # One line per start of the batch (a restarted queue appends), so the
        # commit of every run stays traceable.
        "  echo \"$(date -u +%FT%TZ) $(git log -1 --format=%H)\" >> results/testbed_b/commit_$b.txt",
        "  echo \"$(date -u +%FT%TZ) start $b\"",
        f"  HPA_CLUSTER={CLUSTER} HPA_PLAN=experiment/plan_aws.json HPA_RAW=results/testbed_b/raw "
        f"python3 -u experiment/run_experiments.py --batch $b {('--shard ' + args.shard) if args.shard else ''} "
        ">> results/testbed_b/run_log_$b.txt 2>&1",
        "  echo \"$(date -u +%FT%TZ) end $b exit $?\"",
        "done",
        "echo \"$(date -u +%FT%TZ) queue finished\"",
    ]) + "\n"
    ssh(load, f"cat > {name}", input_bytes=script.encode())
    ssh(load, f"(nohup bash {name} >> /home/ubuntu/queue.log 2>&1 &)")
    log(f"queued {' '.join(args.batches)} at {args.ref}; log: /home/ubuntu/queue.log on the load VM")


def cmd_status(_args) -> None:
    load = ips()["load"]
    out = ssh(load, f"tail -3 /home/ubuntu/queue.log 2>/dev/null; cd {REMOTE_REPO}/results/testbed_b && pgrep -af '[r]un_experiments'; "
                    f"for f in run_log_*.txt; do echo == $f; grep -c ' - done' $f; tail -2 $f; done",
              capture=True, check=False).stdout.decode()
    print(out)


def cmd_fetch(_args) -> None:
    """Copy results/testbed_b from the load VM.

    Revision 4: every cluster's copy goes to results/testbed_b/clusters/<name>/
    (logs, commit files and the environment record have the same names on
    every cluster), and its finished runs are then merged into
    results/testbed_b/raw/, where the analysis reads them. Run names differ
    between clusters (--shard by repetition), so no run is overwritten; a run
    already present is left as it is."""
    import shutil
    load = ips()["load"]
    dest = REPO / "results" / "testbed_b" / "clusters" / CLUSTER
    dest.mkdir(parents=True, exist_ok=True)
    data = ssh(load, f"cd {REMOTE_REPO}/results/testbed_b && tar czf - --exclude=./environment.json "
                     f"--exclude='./run_log_aws_*' --exclude='./commit_aws_*' --exclude=./processed .",
               capture=True, timeout=3600).stdout
    tmp = REPO / "infra" / "aws" / f".fetch_{CLUSTER}.tgz"
    tmp.write_bytes(data)
    sh(["tar", "xzf", str(tmp).replace("\\", "/"), "-C", str(dest).replace("\\", "/")])
    tmp.unlink()
    raw = REPO / "results" / "testbed_b" / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    added = kept = 0
    for run_dir in sorted((dest / "raw").glob("*")) if (dest / "raw").exists() else []:
        if not (run_dir / "done.json").exists():
            continue
        target = raw / run_dir.name
        if target.exists():
            kept += 1
            continue
        shutil.copytree(run_dir, target)
        added += 1
    log(f"fetched cluster {CLUSTER} into {dest.relative_to(REPO)}; {added} finished runs added "
        f"to results/testbed_b/raw, {kept} already there")


def aws_instances() -> list[str]:
    out = sh(["aws", "ec2", "describe-instances", "--profile", PROFILE, "--region", "ap-south-1",
              "--filters", "Name=tag:Project,Values=hpa-eval",
              "Name=instance-state-name,Values=pending,running,stopping,stopped",
              "--query", "Reservations[].Instances[].InstanceId", "--output", "text"],
             capture=True).stdout.decode().split()
    return out


def cmd_stop(_args) -> None:
    sh(["aws", "ec2", "stop-instances", "--profile", PROFILE, "--region", "ap-south-1",
        "--instance-ids", *aws_instances()])
    log("stop requested (EBS volumes remain; compute billing stops)")


def cmd_start(_args) -> None:
    sh(["aws", "ec2", "start-instances", "--profile", PROFILE, "--region", "ap-south-1",
        "--instance-ids", *aws_instances()])
    # A normal apply refreshes the public IPs and, if the operator's address
    # changed, the SSH rule.
    sh(["terraform", "apply", "-input=false", "-auto-approve",
        f"-var=aws_profile={PROFILE}", f"-var=public_key_path={KEY}.pub",
        "-var=admin_cidr=" + urllib.request.urlopen("https://checkip.amazonaws.com").read().decode().strip() + "/32"],
       cwd=TF)
    log(f"started: {ips()}")


def cmd_destroy(_args) -> None:
    my_ip = urllib.request.urlopen("https://checkip.amazonaws.com", timeout=10).read().decode().strip()
    sh(["terraform", "destroy", "-input=false", "-auto-approve", f"-var=admin_cidr={my_ip}/32",
        f"-var=aws_profile={PROFILE}", f"-var=public_key_path={KEY}.pub"], cwd=TF)
    log("testbed destroyed")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("keys", "apply", "status", "fetch", "stop", "start", "destroy"):
        sub.add_parser(name)
    b = sub.add_parser("bootstrap")
    b.add_argument("--ref", default="main")
    b.add_argument("--prepull", help="manifest whose public images every worker pulls, "
                                     "e.g. k8s/teastore/app.yaml (revision 4)")
    r = sub.add_parser("run")
    r.add_argument("batch")
    q = sub.add_parser("queue")
    q.add_argument("--ref", required=True)
    q.add_argument("--after-queue", action="store_true",
                   help="start only after the queue already running has finished")
    q.add_argument("--shard", help="i/n: this cluster runs the repetitions r with r %% n == i")
    q.add_argument("batches", nargs="+")
    args = ap.parse_args()
    globals()[f"cmd_{args.cmd}"](args)


if __name__ == "__main__":
    sys.exit(main())
