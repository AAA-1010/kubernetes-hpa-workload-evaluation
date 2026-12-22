"""Figures for the article, drawn from results/processed/*.csv.

Usage:  python analysis/plots.py      (run analysis/analyze.py first)
Output: paper/figures/*.pdf and *.png
"""

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
PROC = REPO / "results" / "processed"
FIG = REPO / "paper" / "figures"
sys.path.insert(0, str(REPO / "workloads"))
from shapes import users_at  # noqa: E402

CONFIGS = ["fixed", "default", "responsive", "balanced"]
WORKLOADS = ["steady", "bursty", "periodic"]
# Categorical slots 1-4 of the validated default palette, in fixed order.
COLOR = {"fixed": "#2a78d6", "default": "#eb6834", "responsive": "#1baf7a", "balanced": "#eda100"}
# Secondary encoding so the figures also read in grayscale print.
STYLE = {"fixed": "-", "default": "--", "responsive": "-.", "balanced": ":"}
MARKER = {"fixed": "o", "default": "s", "responsive": "^", "balanced": "D"}
INK, MUTED, GRID = "#1f1f1e", "#5f5e5a", "#e4e3df"
NEUTRAL = "#8f8d86"  # all configurations together: no colour of the legend
SLA_MS = 250  # SLA latency threshold (Section "Metrics")

plt.rcParams.update({
    "font.family": "serif", "font.size": 8, "axes.titlesize": 8, "axes.labelsize": 8,
    "legend.fontsize": 7, "xtick.labelsize": 7, "ytick.labelsize": 7,
    "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": MUTED,
    "axes.grid": True, "axes.axisbelow": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "axes.spines.top": False, "axes.spines.right": False, "lines.linewidth": 1.4,
    "savefig.bbox": "tight", "savefig.dpi": 300,
    "pdf.fonttype": 42,  # TrueType: publishers may reject Type 3 fonts
})


def top_legend(fig, ax, ncol: int = 4) -> None:
    """One legend above all panels, so it never covers data."""
    handles, labels = ax.get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=ncol,
               frameon=False, handlelength=2.6)


def save(fig, name: str) -> None:
    FIG.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIG / f"{name}.pdf")
    fig.savefig(FIG / f"{name}.png")
    plt.close(fig)


def load_plan() -> dict:
    return json.loads((REPO / "experiment" / "plan.json").read_text(encoding="utf-8"))


def fig_workloads(plan: dict) -> None:
    # One panel, sized for a single column of a two-column article.
    fig, ax = plt.subplots(figsize=(3.4, 1.6))
    t = np.arange(0, plan["duration_s"])
    styles = {"steady": ("-", INK), "bursty": ("--", INK), "periodic": (":", MUTED)}
    for w in WORKLOADS:
        ls, col = styles[w]
        ax.plot(t, [users_at(w, x, plan) for x in t], color=col, linestyle=ls,
                label=w.capitalize())
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Users (≈ req/s)")
    fig.tight_layout()
    top_legend(fig, ax, ncol=3)
    save(fig, "workloads")


def fig_timeseries(ts: pd.DataFrame, column: str, ylabel: str, name: str, log: bool = False,
                   legend: bool = True) -> None:
    fig, axes = plt.subplots(1, 3, figsize=(7.0, 1.9), sharey=True)
    mean = ts.groupby(["workload", "config", "t"])[column].mean().reset_index()
    for ax, w in zip(axes, WORKLOADS):
        for c in CONFIGS:
            d = mean[(mean["workload"] == w) & (mean["config"] == c)]
            if not d.empty:
                ax.step(d["t"] + 10, d[column], where="pre", color=COLOR[c],
                        linestyle=STYLE[c], label=c.capitalize())
        ax.set_title(w.capitalize())
        ax.set_xlabel("Time (s)")
        if log:
            ax.set_yscale("log")
            ax.axhline(SLA_MS, color=MUTED, linewidth=0.8, linestyle=(0, (1, 1.5)), zorder=1)
            ax.set_yticks([20, 100, 250, 1000], ["20", "100", "250", "1000"])
            ax.yaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    if log:
        axes[1].text(300, SLA_MS * 1.08, "SLA 250 ms", ha="center", va="bottom", fontsize=6,
                     color=MUTED)
    axes[0].set_ylabel(ylabel)
    fig.tight_layout()
    if legend:
        top_legend(fig, axes[0])
    save(fig, name)


def fig_bars(summary: pd.DataFrame) -> None:
    panels = [("lat_p95_ms", "p95 latency (ms)"), ("sla_violation_pct", "SLA violations (%)"),
              ("pod_seconds", "Pod-seconds")]
    fig, axes = plt.subplots(1, 3, figsize=(7.0, 2.1))
    x = np.arange(len(WORKLOADS))
    width = 0.2
    for ax, (metric, label) in zip(axes, panels):
        for i, c in enumerate(CONFIGS):
            d = summary[summary["config"] == c].set_index("workload").reindex(WORKLOADS)
            ax.bar(x + (i - 1.5) * width, d[f"{metric}_mean"], width * 0.9,
                   yerr=d[f"{metric}_std"], color=COLOR[c], label=c.capitalize(),
                   error_kw={"elinewidth": 0.8, "capsize": 1.5, "ecolor": INK})
        ax.set_xticks(x, [w.capitalize() for w in WORKLOADS])
        ax.set_ylabel(label)
        ax.grid(axis="x", visible=False)
    fig.tight_layout(w_pad=2.0)
    top_legend(fig, axes[0])
    save(fig, "summary_bars")


def fig_tradeoff(runs: pd.DataFrame) -> None:
    fig, axes = plt.subplots(1, 3, figsize=(7.0, 1.9), sharey=False)
    for ax, w in zip(axes, WORKLOADS):
        for c in CONFIGS:
            d = runs[(runs["workload"] == w) & (runs["config"] == c)]
            ax.scatter(d["pod_seconds"], d["sla_violation_pct"], s=22, color=COLOR[c],
                       marker=MARKER[c], edgecolors="white", linewidths=0.8, label=c.capitalize())
        ax.set_title(w.capitalize())
        ax.set_xlabel("Pod-seconds")
        ax.set_ylim(bottom=0)
    axes[0].set_ylabel("SLA violations (%)")
    fig.tight_layout()
    top_legend(fig, axes[0])
    save(fig, "tradeoff")


def fig_calibration(plan: dict) -> None:
    # Final pilot (docs/pilot.md, pilot v5): one pod, offered load raised in 60 s steps.
    # Sized for a single column of a two-column article.
    path = REPO / "results" / "pilot" / "v5_rounds10000" / "calibration_summary.csv"
    if not path.exists():
        return
    cal = pd.read_csv(path)
    fig, axes = plt.subplots(1, 2, figsize=(3.4, 1.4))
    axes[0].plot(cal["target_users"], cal["target_users"], color=MUTED, linestyle="--",
                 linewidth=0.8, label="Offered")
    axes[0].plot(cal["target_users"], cal["throughput_rps"], color=INK, marker="o",
                 markersize=2.5, label="Served")
    axes[0].set_xlabel("Offered load (req/s)")
    axes[0].set_ylabel("Throughput (req/s)")
    axes[0].legend(frameon=False, loc="lower right", handlelength=1.8)
    axes[1].plot(cal["target_users"], cal["p95_ms"], color=INK, marker="o", markersize=2.5)
    axes[1].axhline(plan["sla_ms"], color=MUTED, linestyle=":", linewidth=0.9)
    axes[1].text(5, plan["sla_ms"] * 1.08, f"SLA {plan['sla_ms']} ms", color=MUTED, fontsize=6)
    axes[1].set_yscale("log")
    axes[1].set_yticks([100, 200, 500, 1000, 2000], ["100", "200", "500", "1000", "2000"])
    axes[1].yaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    for ax in axes:
        ax.set_xticks([10, 20, 30, 40])
    axes[1].set_xlabel("Offered load (req/s)")
    axes[1].set_ylabel("p95 latency (ms)")
    fig.tight_layout(w_pad=1.0)
    save(fig, "calibration")


def fig_lifecycle() -> None:
    """(a) When failures happen relative to the start of a pod's termination;
    (b) failed requests per terminated pod, Responsive with and without draining."""
    off_path, lc_path = PROC / "failure_offsets.csv", PROC / "lifecycle.csv"
    if not off_path.exists() or not lc_path.exists():
        return
    off = pd.read_csv(off_path)
    off = off[off["config"].isin(CONFIGS)]["seconds_after_termination"].dropna()
    lc = pd.read_csv(lc_path)
    fig, axes = plt.subplots(1, 2, figsize=(3.4, 1.9), gridspec_kw={"width_ratios": [1.15, 1]})
    bins = np.arange(-1, 15.5, 0.5)
    axes[0].hist(off.clip(upper=15), bins=bins, color=NEUTRAL, edgecolor="white", linewidth=0.3)
    axes[0].set_xlim(-1, 15)
    axes[0].set_xticks([0, 5, 10, 15])
    axes[0].set_xlabel("Seconds after\ntermination began")
    axes[0].set_ylabel("Failed requests")
    axes[0].grid(axis="x", visible=False)
    # Only workloads in which Responsive terminated pods (none under steady load).
    series = [("responsive", COLOR["responsive"], "Responsive"),
              ("responsive-drain", INK, "Responsive + drain")]
    rates = {}
    for cfg, _, _ in series:
        for w in WORKLOADS:
            s = lc[(lc["config"] == cfg) & (lc["workload"] == w)]
            if len(s) and s["terminations"].sum():
                rates[(cfg, w)] = s["failures"].sum() / s["terminations"].sum()
    shown = [w for w in WORKLOADS if ("responsive", w) in rates]
    x = np.arange(len(shown))
    width = 0.36
    for i, (cfg, color, label) in enumerate(series):
        vals = [rates.get((cfg, w), np.nan) for w in shown]
        pos = x + (i - 0.5) * width
        axes[1].bar(pos, vals, width, color=color, label=label, linewidth=0)
        for p, v in zip(pos, vals):
            if not np.isfinite(v):
                continue
            if v == 0:
                # A zero-height bar is invisible: mark it on the axis.
                axes[1].hlines(0, p - width * 0.45, p + width * 0.45, color=color,
                               linewidth=1.6, zorder=3, clip_on=False)
            axes[1].text(p, v + 0.04, "0" if v == 0 else f"{v:.1f}", ha="center",
                         va="bottom", fontsize=6, color=INK)
    axes[1].set_xticks(x, [w.capitalize() for w in shown])
    axes[1].set_xlim(-0.55, len(shown) - 0.45)
    axes[1].tick_params(axis="x", length=0)
    axes[1].set_ylabel("Failed requests per\nterminated pod")
    axes[1].grid(axis="x", visible=False)
    top = max(rates.values()) if rates else 1.0
    axes[1].set_ylim(0, top * 1.25)
    axes[1].set_yticks([0, 0.5, 1.0, 1.5])
    for ax, tag in zip(axes, "ab"):
        ax.set_title(f"({tag})", loc="left")
    fig.tight_layout(w_pad=1.0)
    handles, labels = axes[1].get_legend_handles_labels()
    # Above panel (b) only: panel (a) shows all configurations together.
    axes[1].legend(handles, labels, loc="lower center", bbox_to_anchor=(0.5, 1.12), ncol=1,
                   frameon=False, handlelength=1.2, labelspacing=0.3)
    save(fig, "lifecycle")


def fig_openloop(ts: pd.DataFrame) -> None:
    """Open-loop bursty runs: ready pods and SLA violations per 10 s window,
    averaged over the runs of each configuration."""
    d = ts[ts["config"].str.endswith("-open") & (ts["workload"] == "bursty")]
    if d.empty:
        return
    mean = d.groupby(["config", "t"])[["pods_ready", "sla_violation_pct"]].mean().reset_index()
    fig, axes = plt.subplots(2, 1, figsize=(3.4, 2.6), sharex=True)
    for c in CONFIGS:
        s = mean[mean["config"] == f"{c}-open"]
        if s.empty:
            continue
        for ax, col in zip(axes, ["pods_ready", "sla_violation_pct"]):
            ax.step(s["t"] + 10, s[col], where="pre", color=COLOR[c], linestyle=STYLE[c],
                    label=c.capitalize())
    for a, b in load_plan()["workloads"]["bursty"]["bursts_s"]:
        for ax in axes:
            ax.axvspan(a, b, color=GRID, alpha=0.5, linewidth=0)
    axes[0].set_ylabel("Ready pods")
    axes[1].set_ylabel("SLA viol. (%)")
    axes[1].set_xlabel("Time (s)")
    fig.tight_layout(h_pad=0.4)
    top_legend(fig, axes[0], ncol=2)
    save(fig, "openloop")


def fig_sync(runs: pd.DataFrame) -> None:
    """Median latency against arrival synchronisation (share of each second's
    requests sent in its busiest 100 ms): steady runs over the whole run, and the
    quiet 20 req/s phase of the bursty runs, for both generators."""
    if "arrival_sync_pct" not in runs:
        return
    fig, ax = plt.subplots(figsize=(3.4, 1.9))
    loc, opn = runs[runs["generator"] == "locust"], runs[runs["generator"] == "openloop"]
    st = loc[loc["workload"] == "steady"]
    ax.scatter(st["arrival_sync_pct"], st["lat_p50_ms"], s=16, color=INK, marker="o",
               edgecolors="white", linewidths=0.6, label="Locust, steady")
    lb = loc[loc["workload"] == "bursty"]
    ax.scatter(lb["arrival_sync_low_pct"], lb["lat_p50_low_ms"], s=16, color=COLOR["default"],
               marker="s", edgecolors="white", linewidths=0.6, label="Locust, bursty 20 req/s")
    ob = opn[opn["workload"] == "bursty"]
    ax.scatter(ob["arrival_sync_low_pct"], ob["lat_p50_low_ms"], s=22, color=COLOR["fixed"],
               marker="^", edgecolors="white", linewidths=0.6, label="Open loop, bursty 20 req/s")
    ax.set_yscale("log")
    ax.set_yticks([10, 20, 50, 100, 200], ["10", "20", "50", "100", "200"])
    ax.yaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_xlim(0, 105)
    ax.set_xlabel("Requests sent in the busiest 100 ms of each second (%)")
    ax.set_ylabel("Median latency (ms)")
    fig.tight_layout()
    top_legend(fig, ax, ncol=2)
    save(fig, "sync")


def main() -> None:
    plan = load_plan()
    fig_workloads(plan)
    fig_calibration(plan)
    if not (PROC / "run_metrics.csv").exists():
        sys.exit("Run analysis/analyze.py first.")
    runs = pd.read_csv(PROC / "run_metrics.csv")
    summary = pd.read_csv(PROC / "summary.csv")
    ts = pd.read_csv(PROC / "timeseries.csv")
    fig_timeseries(ts, "pods_ready", "Ready pods", "replicas")
    # Shown under the ready-pods panel in one figure, which carries the legend.
    fig_timeseries(ts, "p95_ms", "p95 latency (ms)", "p95_timeseries", log=True, legend=False)
    fig_bars(summary)
    fig_tradeoff(runs)
    fig_lifecycle()
    fig_openloop(ts)
    fig_sync(runs)
    print(f"figures written to {FIG.relative_to(REPO)}")


if __name__ == "__main__":
    main()
