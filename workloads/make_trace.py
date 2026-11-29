"""Builds a trace-driven workload from a public web access log (revision 2).

Input: an HTTP access log in Common Log Format, plain or gzip-compressed,
for example

    host - - [01/Jul/1995:00:00:01 -0400] "GET /path HTTP/1.0" 200 6245

Steps (all fixed before any run uses the result):
  1. count the requests in bins of --bin seconds of trace time;
  2. take --length consecutive bins starting at --start (trace time,
     "DD/Mon/YYYY:HH:MM:SS" as in the log); each bin becomes one second of
     the workload, so the window covers --bin x --length seconds of the log;
  3. scale the counts linearly so that the window's smallest bin maps to the
     plan's base user count and its largest to the peak user count, and round.

Output: workloads/traces/<name>.csv with columns `second`, `count`, `users`
(read by workloads/shapes.py), and <name>.json with the provenance (source
file name and SHA-256, window, bin, scaling, request totals).

The log is untrusted data: run this script with `python -I` and pass the log's
path as an argument; the script only parses it and never executes anything
from it.

Usage:
  python -I workloads/make_trace.py LOG --start 05/Jul/1995:12:00:00 \
      [--bin 6] [--length 600] [--name trace_600s] [--plan experiment/plan_aws.json]
"""

import argparse
import csv
import gzip
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TRACE_DIR = REPO / "workloads" / "traces"
# [01/Jul/1995:00:00:01 -0400]
STAMP = re.compile(rb"\[(\d{2}/[A-Za-z]{3}/\d{4}:\d{2}:\d{2}:\d{2}) ([+-]\d{4})\]")
FMT = "%d/%b/%Y:%H:%M:%S"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_counts(path: Path, start: datetime, bin_s: int, length: int) -> tuple[list[int], dict]:
    """Requests per bin in the window; timestamps are compared in the log's
    local time (the offset is recorded, and must be the same on all lines)."""
    counts = [0] * length
    stats = {"lines": 0, "unparsed": 0, "in_window": 0, "offsets": set()}
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as fh:
        for line in fh:
            stats["lines"] += 1
            m = STAMP.search(line)
            if not m:
                stats["unparsed"] += 1
                continue
            try:
                t = datetime.strptime(m.group(1).decode("ascii"), FMT)
            except ValueError:
                stats["unparsed"] += 1
                continue
            stats["offsets"].add(m.group(2).decode("ascii"))
            i = int((t - start).total_seconds()) // bin_s
            if 0 <= i < length:
                counts[i] += 1
                stats["in_window"] += 1
    stats["offsets"] = sorted(stats["offsets"])
    return counts, stats


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log", type=Path)
    ap.add_argument("--start", required=True, help="window start, DD/Mon/YYYY:HH:MM:SS (log time)")
    ap.add_argument("--bin", type=int, default=6, help="seconds of trace per workload second")
    ap.add_argument("--length", type=int, default=600, help="workload length in seconds")
    ap.add_argument("--name", default="trace_600s")
    ap.add_argument("--plan", type=Path, default=REPO / "experiment" / "plan_aws.json")
    a = ap.parse_args()

    if a.bin < 1 or a.length < 2:
        sys.exit("--bin must be >= 1 and --length >= 2")
    if not a.log.is_file():
        sys.exit(f"no such file: {a.log}")
    start = datetime.strptime(a.start, FMT)
    plan = json.loads(a.plan.read_text(encoding="utf-8"))
    base, peak = plan["users"]["base"], plan["users"]["peak"]

    counts, stats = read_counts(a.log, start, a.bin, a.length)
    if stats["in_window"] == 0:
        sys.exit("no requests in the window; check --start against the log's dates")
    if len(stats["offsets"]) > 1:
        sys.exit(f"log mixes time-zone offsets {stats['offsets']}; window would be ambiguous")
    lo, hi = min(counts), max(counts)
    if hi == lo:
        sys.exit("request count is constant over the window; nothing to scale")
    users = [round(base + (c - lo) * (peak - base) / (hi - lo)) for c in counts]

    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    out = TRACE_DIR / f"{a.name}.csv"
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["second", "count", "users"])
        for s, (c, u) in enumerate(zip(counts, users)):
            w.writerow([s, c, u])
    prov = {
        "source_file": a.log.name, "source_sha256": sha256(a.log),
        "window_start_log_time": a.start, "utc_offset": stats["offsets"][0],
        "bin_s": a.bin, "length_s": a.length, "trace_seconds_covered": a.bin * a.length,
        "scaling": {"min_count": lo, "max_count": hi, "base_users": base, "peak_users": peak},
        "requests_in_window": stats["in_window"], "log_lines": stats["lines"],
        "unparsed_lines": stats["unparsed"],
        "plan": (a.plan.resolve().relative_to(REPO) if a.plan.resolve().is_relative_to(REPO)
                 else a.plan).as_posix(),
    }
    (TRACE_DIR / f"{a.name}.json").write_text(json.dumps(prov, indent=2) + "\n", encoding="utf-8")
    print(f"{out.relative_to(REPO)}: {a.length} s, {stats['in_window']} requests, "
          f"counts {lo}-{hi} per {a.bin} s -> users {base}-{peak}")


if __name__ == "__main__":
    main()
