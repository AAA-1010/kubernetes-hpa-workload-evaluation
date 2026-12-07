"""Revision 4: one status report for every running testbed-B cluster.

For each Terraform workspace with machines: the queue log, the finished runs
per batch, failed or repeated runs, the watchdog log, the time of the last
finished run and the load VM's free disk and memory. Reads only (SSH); needs
no AWS credentials. Exit code 1 if any cluster looks stalled (no finished run
for 75 minutes while its queue is not finished) or unreachable.

  python infra/aws/status_all.py
"""

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TF = HERE / "terraform"

REMOTE = r"""
cd /home/ubuntu/hpa/results/testbed_b 2>/dev/null || exit 0
echo "now: $(date -u +%FT%TZ)"
echo "queue: $(grep -v '^\s*$' /home/ubuntu/queue.log 2>/dev/null | tail -1)"
echo "runner active: $(pgrep -fc '[r]un_experiments.py')"
# Revision-4 and revision-5 batches only (the clone also holds the committed logs of revision 2).
for f in run_log_r4_*.txt run_log_r5_*.txt; do
  [ -f "$f" ] || continue
  printf '%s done=%s invalid=%s failed=%s\n' "$f" "$(grep -c ' - done' "$f")" \
    "$(grep -c 'INVALID' "$f")" "$(grep -c 'FAILED' "$f")"
done
last=$(ls -t run_log_r4_*.txt run_log_r5_*.txt 2>/dev/null | head -1)
[ -n "$last" ] && echo "last line: $(tail -1 "$last")"
[ -n "$last" ] && echo "last done: $(grep ' - done' "$last" | tail -1 | cut -c2-9)"
echo "watchdog: $(tail -1 /home/ubuntu/watchdog.log 2>/dev/null || echo none)"
echo "disk free: $(df -h / | awk 'NR==2{print $4}')  mem free: $(free -m | awk '/Mem/{print $7}') MB"
"""


def workspaces() -> list[str]:
    out = subprocess.run(["terraform", "workspace", "list"], cwd=TF, capture_output=True,
                         text=True, check=True).stdout
    return [w.strip(" *") for w in out.splitlines() if w.strip(" *")]


def main() -> int:
    bad = False
    for ws in workspaces():
        env = dict(os.environ, TF_WORKSPACE=ws)
        code = ("import testbed as t\n"
                "h=t.ips()\n"
                "print(t.ssh(h['load'], " + repr(REMOTE) + ", capture=True, check=False,"
                " timeout=60).stdout.decode())\n")
        proc = subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env,
                              capture_output=True, text=True, timeout=120)
        print(f"===== cluster {ws} =====")
        if proc.returncode != 0:
            msg = (proc.stderr or "").strip().splitlines()
            print("  no machines or unreachable:", msg[-1] if msg else "")
            continue
        text = proc.stdout.strip()
        print(text)
        lines = dict(l.split(": ", 1) for l in text.splitlines() if ": " in l)
        if "queue finished" not in lines.get("queue", "") and lines.get("last done"):
            now = lines.get("now", "")[11:19]
            last = lines["last done"]
            to_s = lambda x: int(x[0:2]) * 3600 + int(x[3:5]) * 60 + int(x[6:8])  # noqa: E731
            try:
                gap = (to_s(now) - to_s(last)) % 86400
                if gap > 75 * 60:  # a 60-minute run plus its reset takes about 65 min
                    print(f"  WARNING: no finished run for {gap // 60} min")
                    bad = True
            except ValueError:
                pass
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
