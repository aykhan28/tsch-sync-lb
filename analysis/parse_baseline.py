#!/usr/bin/env python3
"""Parse dual-TSCH baseline logs and compute per-seed and aggregate metrics.

Input : logs/<prefix>_seed<N>.log (Cooja testlog: "<time_us> ID:<id> <EVENT k=v ...>")
Output: docs/<prefix>_results.json, docs/figures/<prefix>_metrics.png,
        docs/figures/<prefix>_topology.png, compact JSON summary on stdout.

All times are taken from the Cooja timestamp (global simulation time); the
t_ms fields printed by the firmware are mote-local and only informative.

Usage: ./.venv/bin/python analysis/parse_baseline.py [--prefix baseline]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scenarios"))
import topology as topo  # noqa: E402

LOGS = ROOT / "logs"
DOCS = ROOT / "docs"
FIG_DIR = DOCS / "figures"
DPI = 300

WARMUP_S = 300.0          # network formation must be complete before this
PRE_WINDOW_S = (300.0, 450.0)
POST_WINDOW_S = (750.0, 1200.0)
PDR_WINDOW_S = (300.0, 1170.0)  # generation window; 30 s drain before the end
HANDOFF_NODE = 4
SUBTREE_NODE = 2

LINE_RE = re.compile(r"^(\d+) ID:(\d+) (\w+)(.*)$")
KV_RE = re.compile(r"(\w+)=(\S+)")


@dataclass
class Event:
    t: float          # seconds (Cooja simulation time)
    mote: int
    kind: str
    kv: dict = field(default_factory=dict)


def load(path: Path) -> list[Event]:
    events = []
    for line in path.read_text().splitlines():
        m = LINE_RE.match(line.strip())
        if not m:
            continue
        kv = dict(KV_RE.findall(m.group(4)))
        events.append(Event(int(m.group(1)) / 1e6, int(m.group(2)), m.group(3), kv))
    return events


def jain(x: list[float]) -> float:
    x = np.asarray(x, dtype=float)
    return float(x.sum() ** 2 / (len(x) * (x ** 2).sum())) if (x ** 2).sum() > 0 else float("nan")


def in_window(t: float, w: tuple[float, float]) -> bool:
    return w[0] <= t < w[1]


def analyze(events: list[Event]) -> dict:
    tx = {}                                   # (src, seq) -> t
    rx = {}                                   # (src, seq) -> (t, root, hops)
    for e in events:
        if e.kind == "DATA_TX":
            tx[(e.mote, int(e.kv["seq"]))] = e.t
        elif e.kind == "DATA_RX":
            key = (int(e.kv["src"]), int(e.kv["seq"]))
            rx.setdefault(key, (e.t, int(e.kv["root"]), int(e.kv["hops"])))

    first_rx = {}
    for (src, _), (t, _, _) in rx.items():
        first_rx[src] = min(first_rx.get(src, t), t)
    sensors = sorted({src for src, _ in tx})
    formation_s = max(first_rx.get(s, float("inf")) for s in sensors)

    def first(kind: str, mote: int, after: float = 0.0):
        return next((e for e in events if e.kind == kind and e.mote == mote and e.t >= after), None)

    hs = first("HANDOFF_START", HANDOFF_NODE)
    if hs is None:
        raise ValueError("no HANDOFF_START found")
    t_hs = hs.t
    old_root = int(hs.kv["from"][1:])
    new_root = int(hs.kv["to"][1:])
    hd = first("HANDOFF_DONE", HANDOFF_NODE, t_hs)
    rj = first("REJOIN_DONE", SUBTREE_NODE, t_hs)
    sub_left = first("TSCH_LEFT", SUBTREE_NODE, t_hs)

    handoff = {}
    for node, done_ev in ((HANDOFF_NODE, hd), (SUBTREE_NODE, rj)):
        new_rx = sorted(t for (s, _), (t, r, _) in rx.items() if s == node and r == new_root and t >= t_hs)
        old_rx = sorted(t for (s, _), (t, r, _) in rx.items() if s == node and r == old_root and t < t_hs + 120)
        t_new = new_rx[0] if new_rx else None
        lost = [seq for (s, seq), t in tx.items()
                if s == node and t_new is not None and t_hs <= t <= t_new and (s, seq) not in rx]
        handoff[node] = {
            "outage_ms": (t_new - t_hs) * 1e3 if t_new else None,
            "rejoin_ms": (done_ev.t - t_hs) * 1e3 if done_ev else None,
            "gap_since_last_old_rx_ms": (t_new - old_rx[-1]) * 1e3 if (t_new and old_rx) else None,
            "lost_packets": len(lost),
            "delivered_to_new_root": t_new is not None,
        }
    handoff[SUBTREE_NODE]["desync_after_ms"] = (sub_left.t - t_hs) * 1e3 if sub_left else None

    def load_per_root(w):
        cnt = defaultdict(int)
        for (t, r, _) in rx.values():
            if in_window(t, w):
                cnt[r] += 1
        dur = w[1] - w[0]
        return {r: cnt[r] / dur for r in (1, 2)}

    pre, post = load_per_root(PRE_WINDOW_S), load_per_root(POST_WINDOW_S)

    gen = [k for k, t in tx.items() if in_window(t, PDR_WINDOW_S)]
    got = [k for k in gen if k in rx]
    lat = [(rx[k][0] - tx[k]) * 1e3 for k in got]
    hops = [rx[k][2] for k in got]

    dc = [float(e.kv["dc_tx"]) + float(e.kv["dc_rx"]) for e in events
          if e.kind == "TELEM" and e.t >= WARMUP_S]
    dc_tx = [float(e.kv["dc_tx"]) for e in events if e.kind == "TELEM" and e.t >= WARMUP_S]
    rej = max((int(e.kv["rej_eb"]) for e in events if e.kind == "TELEM"), default=0)

    root_start = {int(e.kv["root"]): (e.t, int(e.kv["asn"])) for e in events if e.kind == "ROOT_START"}
    r2_offset_ms = (root_start[2][0] - root_start[1][0]) * 1e3 if len(root_start) == 2 else None

    checks = {
        "handoff_start": True,
        "handoff_done": hd is not None,
        "node4_delivered_to_R1": handoff[HANDOFF_NODE]["delivered_to_new_root"],
        "node2_delivered_to_R1": handoff[SUBTREE_NODE]["delivered_to_new_root"],
        "formed_before_warmup": formation_s < WARMUP_S,
    }
    return {
        "checks": checks,
        "verified": all(checks.values()),
        "formation_s": formation_s,
        "r2_start_offset_ms": r2_offset_ms,
        "handoff_time_s": t_hs,
        "handoff": {str(k): v for k, v in handoff.items()},
        "load_pre_pkt_s": pre,
        "load_post_pkt_s": post,
        "jain_pre": jain(list(pre.values())),
        "jain_post": jain(list(post.values())),
        "pdr_pct": 100.0 * len(got) / len(gen) if gen else float("nan"),
        "packets_generated": len(gen),
        "packets_received": len(got),
        "latency_ms_mean": float(np.mean(lat)),
        "latency_ms_p95": float(np.percentile(lat, 95)),
        "hops_mean": float(np.mean(hops)),
        "radio_dc_pct_mean": float(np.mean(dc)),
        "radio_dc_tx_pct_mean": float(np.mean(dc_tx)),
        "rejected_ebs_max_node": rej,
    }


METRICS = {
    "outage_node4_ms": lambda r: r["handoff"]["4"]["outage_ms"],
    "outage_node2_ms": lambda r: r["handoff"]["2"]["outage_ms"],
    "rejoin_node4_ms": lambda r: r["handoff"]["4"]["rejoin_ms"],
    "rejoin_node2_ms": lambda r: r["handoff"]["2"]["rejoin_ms"],
    "desync_node2_ms": lambda r: r["handoff"]["2"]["desync_after_ms"],
    "lost_node4": lambda r: r["handoff"]["4"]["lost_packets"],
    "lost_node2": lambda r: r["handoff"]["2"]["lost_packets"],
    "lost_total": lambda r: r["handoff"]["4"]["lost_packets"] + r["handoff"]["2"]["lost_packets"],
    "load_R1_pre": lambda r: r["load_pre_pkt_s"][1],
    "load_R2_pre": lambda r: r["load_pre_pkt_s"][2],
    "load_R1_post": lambda r: r["load_post_pkt_s"][1],
    "load_R2_post": lambda r: r["load_post_pkt_s"][2],
    "jain_pre": lambda r: r["jain_pre"],
    "jain_post": lambda r: r["jain_post"],
    "pdr_pct": lambda r: r["pdr_pct"],
    "latency_ms": lambda r: r["latency_ms_mean"],
    "latency_p95_ms": lambda r: r["latency_ms_p95"],
    "radio_dc_pct": lambda r: r["radio_dc_pct_mean"],
    "formation_s": lambda r: r["formation_s"],
    "r2_start_offset_ms": lambda r: r["r2_start_offset_ms"],
}


def aggregate(per_seed: dict[int, dict]) -> dict:
    out = {}
    for name, fn in METRICS.items():
        vals = np.array([fn(r) for r in per_seed.values()], dtype=float)
        out[name] = {"mean": float(vals.mean()),
                     "std": float(vals.std(ddof=1)) if len(vals) > 1 else 0.0,
                     "values": vals.tolist()}
    return out


def plot_topology(path: Path) -> None:
    fig, ax = plt.subplots(figsize=(8, 5.2))
    colors = {1: "#1f4e79", 2: "#c0504d"}
    for a, b in topo.links():
        (xa, ya), (xb, yb) = topo.POSITIONS[a], topo.POSITIONS[b]
        cross = topo.home_net(a) != topo.home_net(b)
        ax.plot([xa, xb], [ya, yb], color="#7f7f7f" if not cross else "#e46c0a",
                ls="-" if not cross else "--", lw=1 if not cross else 1.8, zorder=1)
    for mid, (x, y) in topo.POSITIONS.items():
        net = topo.home_net(mid)
        is_root = mid in topo.ROOTS
        ax.scatter(x, y, s=420 if is_root else 260, marker="s" if is_root else "o",
                   color=colors[net], edgecolor="black", zorder=3)
        ax.text(x, y, f"R{net}" if is_root else str(mid), color="white", ha="center",
                va="center", fontsize=8, weight="bold", zorder=4)
        if is_root:
            ax.text(x + 8, y + 8, f"id {mid}", ha="left", va="bottom", fontsize=7)
    x4, y4 = topo.POSITIONS[HANDOFF_NODE]
    ax.add_patch(plt.Circle((x4, y4), topo.TX_RANGE_M, fill=False, ls=":", color="#4f6228"))
    ax.add_patch(plt.Circle((x4, y4), topo.INT_RANGE_M, fill=False, ls=":", color="#9bbb59", alpha=0.6))
    ax.annotate("node 4: handoff R2 → R1 at t = 450 s\n(subtree: node 2)", xy=(x4, y4), xytext=(25, 80),
                fontsize=8, arrowprops=dict(arrowstyle="->", lw=0.8))
    handles = [plt.Line2D([], [], marker="o", ls="", color=colors[1], label="R1 network (PAN 0x5101, 1 pkt/30 s)"),
               plt.Line2D([], [], marker="o", ls="", color=colors[2], label="R2 network (PAN 0x5102, 1 pkt/10 s)"),
               plt.Line2D([], [], color="#7f7f7f", label=f"TX link (≤ {topo.TX_RANGE_M:g} m)"),
               plt.Line2D([], [], color="#e46c0a", ls="--", label="cross-network link 1–4"),
               plt.Line2D([], [], color="#4f6228", ls=":", label=f"node 4 TX / INT range ({topo.TX_RANGE_M:g} / {topo.INT_RANGE_M:g} m)")]
    ax.legend(handles=handles, fontsize=7, loc="upper center", ncol=2, bbox_to_anchor=(0.5, -0.14))
    ax.set_aspect("equal")
    ax.set_xlim(-30, 230)
    ax.set_ylim(-75, 105)
    ax.set_xlabel("x (m)")
    ax.set_ylabel("y (m)")
    ax.set_title("Dual-TSCH baseline topology (Cooja UDGM Distance Loss, 14 motes)", weight="bold")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=DPI)
    plt.close(fig)


def plot_metrics(agg: dict, n_seeds: int, path: Path) -> None:
    def ms(name):
        return agg[name]["mean"], agg[name]["std"]

    fig, axes = plt.subplots(1, 4, figsize=(15, 4.2))
    c4, c2 = "#4f81bd", "#c0504d"

    ax = axes[0]
    labels = ["node 4\n(handoff)", "node 2\n(subtree)"]
    for i, (o, j, c) in enumerate([("outage_node4_ms", "rejoin_node4_ms", c4), ("outage_node2_ms", "rejoin_node2_ms", c2)]):
        m, s = ms(o)
        ax.bar(i - 0.18, m / 1e3, 0.36, yerr=s / 1e3, capsize=4, color=c, label="outage (first delivery)" if i == 0 else None)
        m, s = ms(j)
        ax.bar(i + 0.18, m / 1e3, 0.36, yerr=s / 1e3, capsize=4, color=c, alpha=0.45, hatch="//",
               label="RPL rejoin (reachable)" if i == 0 else None)
    ax.set_xticks([0, 1], labels)
    ax.set_ylabel("Time after HANDOFF_START (s)")
    ax.set_title("(a) Handoff interruption")
    ax.legend(fontsize=7)

    ax = axes[1]
    for i, (k, c) in enumerate([("lost_node4", c4), ("lost_node2", c2), ("lost_total", "#7f7f7f")]):
        m, s = ms(k)
        ax.bar(i, m, 0.6, yerr=s, capsize=4, color=c)
    ax.set_xticks([0, 1, 2], ["node 4", "node 2", "total"])
    ax.set_ylabel("Packets lost during handoff")
    ax.set_title("(b) Handoff packet loss")

    ax = axes[2]
    x = np.arange(2)
    for i, (phase, c) in enumerate([("pre", "#9bbb59"), ("post", "#8064a2")]):
        vals = [ms(f"load_R{r}_{phase}") for r in (1, 2)]
        ax.bar(x + (i - 0.5) * 0.36, [v[0] for v in vals], 0.36, yerr=[v[1] for v in vals], capsize=4, color=c,
               label=f"{phase}-handoff (Jain {agg[f'jain_{phase}']['mean']:.3f} ± {agg[f'jain_{phase}']['std']:.3f})")
    ax.set_xticks(x, ["R1", "R2"])
    ax.set_ylabel("Delivered load (pkt/s)")
    ax.set_title("(c) Per-root load and Jain index")
    ax.legend(fontsize=7)

    ax = axes[3]
    names = [("pdr_pct", "PDR (%)"), ("radio_dc_pct", "Radio DC (%)")]
    for i, (k, lab) in enumerate(names):
        m, s = ms(k)
        ax.bar(i, m, 0.6, yerr=s, capsize=4, color=["#1f4e79", "#f2c14e"][i])
        ax.text(i, m + s + 1, f"{m:.1f}", ha="center", fontsize=8)
    ax.set_xticks([0, 1], [n[1] for n in names])
    ax.set_ylabel("Percent (%)")
    ax.set_ylim(0, 110)
    m, s = ms("latency_ms")
    ax.set_title(f"(d) PDR, radio DC\n(latency {m:.0f} ± {s:.0f} ms)")

    fig.suptitle(f"Baseline break-before-make handoff — mean ± std over {n_seeds} seeds", weight="bold")
    fig.tight_layout()
    fig.savefig(path, dpi=DPI)
    plt.close(fig)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="baseline")
    a = ap.parse_args()
    files = sorted(LOGS.glob(f"{a.prefix}_seed*.log"))
    files = [f for f in files if re.fullmatch(rf"{a.prefix}_seed\d+\.log", f.name)]
    if not files:
        print(json.dumps({"error": "no logs found"}))
        return 1
    per_seed = {int(re.search(r"seed(\d+)", f.name).group(1)): analyze(load(f)) for f in files}
    agg = aggregate(per_seed)
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    out = {"windows_s": {"warmup": WARMUP_S, "pre": PRE_WINDOW_S, "post": POST_WINDOW_S, "pdr": PDR_WINDOW_S},
           "seeds": sorted(per_seed), "aggregate": agg, "per_seed": per_seed}
    (DOCS / f"{a.prefix}_results.json").write_text(json.dumps(out, indent=2) + "\n")
    plot_topology(FIG_DIR / f"{a.prefix}_topology.png")
    plot_metrics(agg, len(per_seed), FIG_DIR / f"{a.prefix}_metrics.png")
    summary = {"seeds": sorted(per_seed), "verified": {s: r["verified"] for s, r in per_seed.items()},
               "checks": {s: r["checks"] for s, r in per_seed.items() if not r["verified"]},
               **{k: f"{v['mean']:.3f} ± {v['std']:.3f}" for k, v in agg.items()}}
    print(json.dumps(summary, indent=1))
    return 0 if all(r["verified"] for r in per_seed.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
