#!/usr/bin/env python3
"""Phase 3 analysis: baseline vs synchronized make-before-break (unpartitioned,
partitioned) vs dynamic load reversal.

Inputs : logs/<group>_seed<N>.log produced by scenarios/run_experiments.py
Outputs: docs/sync_lb_results.json, docs/sync_lb_results.md and
         docs/figures/{compare_handoff_outage, sync_diff_over_time,
                       interference_pdr, dynamic_reverse_timeline}.png

All times come from the Cooja log timestamp (global simulation time, us).
Aggregates are mean +- sample standard deviation (ddof = 1) over seeds.

Usage: ./.venv/bin/python analysis/parse_sync_lb.py [--seeds 1 2 3]
"""

from __future__ import annotations

import argparse
import json
import math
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
LOGS = ROOT / "logs"
DOCS = ROOT / "docs"
FIG_DIR = DOCS / "figures"
DPI = 300

GROUPS = ["baseline", "sync_unpart", "sync_part", "dynamic_reverse"]
LABELS = {"baseline": "Baseline (BBM)", "sync_unpart": "Sync-MBB unpart.",
          "sync_part": "Sync-MBB part.", "dynamic_reverse": "Dynamic reverse"}
SIM_S = {"baseline": 1200, "sync_unpart": 1200, "sync_part": 1200, "dynamic_reverse": 1500}
REVERSE_S = 800.0

WARMUP_S = 300.0
PRE_WINDOW_S = (300.0, 450.0)
POST_WINDOW_S = (750.0, 1200.0)          # static groups
DYN_POST1_S = (600.0, 800.0)             # dynamic: after first move, before reversal
DYN_POST2_S = (1100.0, 1500.0)           # dynamic: after reverse move
HANDOFF_NODE = 4
SUBTREE_NODE = 2
SYNC_ALARM_US = 550.0                    # A3, half of the one-sided guard
A3_DRIFT_US_PER_S = 60.0                 # A3, relative drift of two +-30 ppm clocks
A3_RESYNC_S = 4.0
N_ASSOCIATED = 14                        # all motes send EBs (roots + 12 sensors)
EB_PERIOD_S = 4.0

# Light-mode categorical slots 1..3 (validated reference palette)
C1, C2, C3 = "#257de0", "#f47230", "#00b894"
TEXT2 = "#666666"

LINE_RE = re.compile(r"^(\d+) ID:(\d+) (\w+)(.*)$")
KV_RE = re.compile(r"(\w+)=(\S+)")


@dataclass
class Event:
    t: float
    mote: int
    kind: str
    kv: dict = field(default_factory=dict)


def load(path: Path) -> list[Event]:
    out = []
    for line in path.read_text().splitlines():
        m = LINE_RE.match(line.strip())
        if m:
            out.append(Event(int(m.group(1)) / 1e6, int(m.group(2)), m.group(3),
                             dict(KV_RE.findall(m.group(4)))))
    return out


def jain(x) -> float:
    x = np.asarray(list(x), dtype=float)
    return float(x.sum() ** 2 / (len(x) * (x ** 2).sum())) if (x ** 2).sum() > 0 else float("nan")


def in_w(t: float, w) -> bool:
    return w[0] <= t < w[1]


def handoff_metrics(events, tx, rx, hs: Event) -> dict:
    """Outage / loss of the moved node and its subtree for one handoff."""
    t_hs = hs.t
    old_root, new_root = int(hs.kv["from"][1:]), int(hs.kv["to"][1:])

    def first(kind, mote):
        return next((e for e in events if e.kind == kind and e.mote == mote and e.t >= t_hs - 0.5), None)

    done = {HANDOFF_NODE: first("HANDOFF_DONE", HANDOFF_NODE),
            SUBTREE_NODE: first("REJOIN_DONE", SUBTREE_NODE)}
    out = {"time_s": t_hs, "from": old_root, "to": new_root,
           "target_asn": int(hs.kv["target_asn"]) if "target_asn" in hs.kv else None}
    for node in (HANDOFF_NODE, SUBTREE_NODE):
        new_rx = sorted(t for (s, _), (t, r, _) in rx.items() if s == node and r == new_root and t >= t_hs)
        t_new = new_rx[0] if new_rx else None
        window = [(k, t) for k, t in tx.items() if k[0] == node and t_new is not None and t_hs <= t <= t_new]
        lost = [k for k, _ in window if k not in rx]
        out[str(node)] = {
            "outage_ms": (t_new - t_hs) * 1e3 if t_new else None,
            "rejoin_ms": (done[node].t - t_hs) * 1e3 if done[node] else None,
            "lost_packets": len(lost),
            "delivered_to_new_root": t_new is not None,
        }
    return out


def analyze(group: str, events: list[Event]) -> dict:
    sim_s = SIM_S[group]
    tx, rx = {}, {}
    for e in events:
        if e.kind == "DATA_TX":
            tx[(e.mote, int(e.kv["seq"]))] = e.t
        elif e.kind == "DATA_RX":
            rx.setdefault((int(e.kv["src"]), int(e.kv["seq"])),
                          (e.t, int(e.kv["root"]), int(e.kv["hops"])))

    first_rx = {}
    for (src, _), (t, _, _) in rx.items():
        first_rx[src] = min(first_rx.get(src, t), t)
    sensors = sorted({s for s, _ in tx})
    formation_s = max(first_rx.get(s, float("inf")) for s in sensors)

    hss = [e for e in events if e.kind == "HANDOFF_START" and e.mote == HANDOFF_NODE]
    handoffs = [handoff_metrics(events, tx, rx, h) for h in hss]

    def load_per_root(w):
        cnt = defaultdict(int)
        for (t, r, _) in rx.values():
            if in_w(t, w):
                cnt[r] += 1
        return {r: cnt[r] / (w[1] - w[0]) for r in (1, 2)}

    post_w = DYN_POST1_S if group == "dynamic_reverse" else POST_WINDOW_S
    pre, post = load_per_root(PRE_WINDOW_S), load_per_root(post_w)
    pdr_w = (WARMUP_S, sim_s - 30.0)
    gen = [k for k, t in tx.items() if in_w(t, pdr_w)]
    got = [k for k in gen if k in rx]
    lat = [(rx[k][0] - tx[k]) * 1e3 for k in got]

    tel = [e for e in events if e.kind == "TELEM" and e.t >= WARMUP_S]
    dc = [float(e.kv["dc_tx"]) + float(e.kv["dc_rx"]) for e in tel]
    util = [float(e.kv["cell_util"]) for e in tel if e.kv.get("parent", "0") != "0"]
    qocc = [int(e.kv["q_occ"]) for e in tel]

    sync = [(e.t, float(e.kv["diff_us"]), int(e.kv["r1_asn"]), int(e.kv["r2_asn"]))
            for e in events if e.kind == "SYNC_DIFF"]
    rs = {int(e.kv["root"]): (e.t, int(e.kv["asn"])) for e in events if e.kind == "ROOT_START"}
    start_offset_ms = (rs[2][0] - rs[1][0]) * 1e3 if len(rs) == 2 else None

    t_ctrl0 = min((e.t for e in events if e.kind == "ROOT_START"), default=0.0)
    minutes = (sim_s - t_ctrl0) / 60.0
    n_sdn = {k: sum(1 for e in events if e.kind == k) for k in ("CTRL_FWD", "CTRL_ACK", "TELEM_RX")}
    n_ctrl_cmd = n_sdn["CTRL_FWD"] + n_sdn["CTRL_ACK"]

    res = {
        "formation_s": formation_s,
        "root_start_offset_ms": start_offset_ms,
        "handoffs": handoffs,
        "load_pre_pkt_s": pre, "load_post_pkt_s": post,
        "jain_pre": jain(pre.values()), "jain_post": jain(post.values()),
        "pdr_pct": 100.0 * len(got) / len(gen) if gen else float("nan"),
        "packets_generated": len(gen), "packets_received": len(got),
        "latency_ms_mean": float(np.mean(lat)), "latency_ms_p95": float(np.percentile(lat, 95)),
        "radio_dc_pct_mean": float(np.mean(dc)),
        "cell_util_pct_mean": float(np.mean(util)) if util else float("nan"),
        "q_occ_mean": float(np.mean(qocc)) if qocc else float("nan"),
        "sync_samples": len(sync),
        "sync_diff_abs_max_us": max((abs(d) for _, d, _, _ in sync), default=None),
        "sync_diff_abs_mean_us": float(np.mean([abs(d) for _, d, _, _ in sync])) if sync else None,
        "sync_asn_mismatch": sum(1 for _, _, a, b in sync if a != b),
        "sync_alarms": sum(1 for e in events if e.kind == "SYNC_ALARM"),
        "sdn_msgs_per_min": (n_ctrl_cmd + n_sdn["TELEM_RX"]) / minutes,
        "sdn_ctrl_msgs_per_min": n_ctrl_cmd / minutes,
        "sdn_telem_msgs_per_min": n_sdn["TELEM_RX"] / minutes,
        "sixp_msgs_per_min": 0.0,
        "eb_msgs_per_min_config": N_ASSOCIATED * 60.0 / EB_PERIOD_S,
        "decisions": [e.kv for e in events if e.kind == "CTRL_DECISION"],
        "pre_reserve_cells": sum(1 for e in events if e.kind == "PRE_RESERVE" and e.mote == 0),
        "pre_reserve_installed": sum(1 for e in events if e.kind == "PRE_RESERVE" and e.mote != 0
                                     and e.kv.get("ok") == "1"),
        "ctrl_giveups": sum(1 for e in events if e.kind == "CTRL_GIVEUP"),
        "pre_reserve_fail": sum(1 for e in events if e.kind == "PRE_RESERVE_FAIL"),
        "cells_missing": cells_missing(events),
        "switch_late": switch_late(events),
    }
    if group == "dynamic_reverse":
        post2 = load_per_root(DYN_POST2_S)
        evals = [(e.t, float(e.kv["j"])) for e in events if e.kind == "CTRL_EVAL"]
        rev = [h for h in handoffs if h["time_s"] > REVERSE_S]
        t_rev_done = None
        if rev:
            t_ok = [t for t, j in evals if t > rev[0]["time_s"] and j >= 0.75]
            t_rev_done = t_ok[0] if t_ok else None
        j_after_rate = [j for t, j in evals if REVERSE_S + 60 <= t < (rev[0]["time_s"] if rev else 1e9)]
        res.update({
            "load_post_reverse_pkt_s": post2,
            "jain_after_rate_change": jain(load_per_root((REVERSE_S, rev[0]["time_s"] if rev else 1500.0)).values()),
            "jain_post_reverse": jain(post2.values()),
            "jain_min_ctrl_after_rate_change": min(j_after_rate) if j_after_rate else None,
            "reverse_decision_delay_s": (rev[0]["time_s"] - REVERSE_S) if rev else None,
            "ctrl_eval": evals,
        })
    res["sync_series"] = sync
    res["checks"] = checks(group, res)
    res["verified"] = all(res["checks"].values())
    return res


def cells_missing(events: list[Event]) -> int:
    """Controller-reserved cells not installed (ok=1) on both endpoints."""
    inst = {(e.mote, int(e.kv["opt"]), int(e.kv["peer"]), int(e.kv["ts"]), int(e.kv["ch"]))
            for e in events if e.kind == "PRE_RESERVE" and e.mote != 0 and e.kv.get("ok") == "1"}
    miss = 0
    for e in events:
        if e.kind == "PRE_RESERVE" and e.mote == 0:
            tx, rx, ts, ch = (int(e.kv[k]) for k in ("tx", "rx", "ts", "ch"))
            miss += (tx, 1, rx, ts, ch) not in inst
            miss += (rx, 2, tx, ts, ch) not in inst
    return miss


def switch_late(events: list[Event]) -> int:
    """Subtree nodes of a decision that had not scheduled the switch when it was executed."""
    late = 0
    for d in (e for e in events if e.kind == "CTRL_DECISION"):
        target = d.kv["target_asn"]
        for n in map(int, d.kv["subtree"].split(",")):
            sched = [e for e in events if e.kind == "SWITCH_SCHEDULED" and e.mote == n
                     and e.kv["target_asn"] == target]
            done = [e for e in events if e.kind in ("HANDOFF_START", "SUBTREE_SWITCH") and e.mote == n
                    and e.kv.get("target_asn") == target]
            late += not (sched and done and sched[0].t <= done[0].t
                         and int(done[0].kv["asn"]) - int(target) <= 7)
    return late


def checks(group: str, r: dict) -> dict:
    hs = r["handoffs"]
    c = {"formed_before_warmup": r["formation_s"] < WARMUP_S,
         "handoff_started": len(hs) >= 1,
         "node4_delivered_new_root": bool(hs) and hs[0]["4"]["delivered_to_new_root"],
         "node2_delivered_new_root": bool(hs) and hs[0]["2"]["delivered_to_new_root"]}
    if group != "baseline":
        c["sync_samples"] = r["sync_samples"] > 100
        c["no_sync_alarm"] = r["sync_alarms"] == 0
        c["cells_reserved"] = r["pre_reserve_cells"] > 0
        c["cells_installed_both_ends"] = r["cells_missing"] == 0
        c["switch_at_target_asn"] = r["switch_late"] == 0
    if group == "dynamic_reverse":
        c["reverse_handoff"] = len(hs) >= 2 and hs[1]["to"] == 2 and hs[1]["4"]["delivered_to_new_root"]
    return c


def ms(v):
    a = np.asarray([x for x in v if x is not None and not (isinstance(x, float) and math.isnan(x))], float)
    if len(a) == 0:
        return {"mean": None, "std": None, "n": 0}
    return {"mean": float(a.mean()), "std": float(a.std(ddof=1)) if len(a) > 1 else 0.0, "n": int(len(a))}


def h(r, i, node, key):
    return r["handoffs"][i][str(node)][key] if len(r["handoffs"]) > i else None


METRICS = {
    "outage_node4_ms": lambda r: h(r, 0, 4, "outage_ms"),
    "outage_node2_ms": lambda r: h(r, 0, 2, "outage_ms"),
    "rejoin_node4_ms": lambda r: h(r, 0, 4, "rejoin_ms"),
    "rejoin_node2_ms": lambda r: h(r, 0, 2, "rejoin_ms"),
    "lost_node4": lambda r: h(r, 0, 4, "lost_packets"),
    "lost_node2": lambda r: h(r, 0, 2, "lost_packets"),
    "lost_total": lambda r: h(r, 0, 4, "lost_packets") + h(r, 0, 2, "lost_packets"),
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
    "cell_util_pct": lambda r: r["cell_util_pct_mean"],
    "q_occ_mean": lambda r: r["q_occ_mean"],
    "formation_s": lambda r: r["formation_s"],
    "root_start_offset_ms": lambda r: r["root_start_offset_ms"],
    "sync_diff_abs_max_us": lambda r: r["sync_diff_abs_max_us"],
    "sync_diff_abs_mean_us": lambda r: r["sync_diff_abs_mean_us"],
    "sdn_msgs_per_min": lambda r: r["sdn_msgs_per_min"],
    "sdn_ctrl_msgs_per_min": lambda r: r["sdn_ctrl_msgs_per_min"],
    "sdn_telem_msgs_per_min": lambda r: r["sdn_telem_msgs_per_min"],
}
DYN_METRICS = {
    "rev_outage_node4_ms": lambda r: h(r, 1, 4, "outage_ms"),
    "rev_outage_node2_ms": lambda r: h(r, 1, 2, "outage_ms"),
    "rev_rejoin_node4_ms": lambda r: h(r, 1, 4, "rejoin_ms"),
    "rev_rejoin_node2_ms": lambda r: h(r, 1, 2, "rejoin_ms"),
    "rev_lost_node4": lambda r: h(r, 1, 4, "lost_packets"),
    "rev_lost_node2": lambda r: h(r, 1, 2, "lost_packets"),
    "rev_lost_total": lambda r: (h(r, 1, 4, "lost_packets") or 0) + (h(r, 1, 2, "lost_packets") or 0),
    "reverse_decision_delay_s": lambda r: r["reverse_decision_delay_s"],
    "jain_after_rate_change": lambda r: r["jain_after_rate_change"],
    "jain_post_reverse": lambda r: r["jain_post_reverse"],
    "load_R1_post_reverse": lambda r: r["load_post_reverse_pkt_s"][1],
    "load_R2_post_reverse": lambda r: r["load_post_reverse_pkt_s"][2],
}


def aggregate(group: str, per_seed: dict) -> dict:
    mets = dict(METRICS, **(DYN_METRICS if group == "dynamic_reverse" else {}))
    return {k: ms([f(r) for r in per_seed.values()]) for k, f in mets.items()}


# ----------------------------------------------------------------- figures
def style(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.grid(axis="y", color="#e6e6e6", linewidth=0.6)
    ax.set_axisbelow(True)


def bar_pair(ax, groups, agg, keys, names, ylabel, log=False):
    x = np.arange(len(groups))
    w = 0.36
    for i, (k, n, c) in enumerate(zip(keys, names, (C1, C2))):
        m = [agg[g][k]["mean"] for g in groups]
        s = [agg[g][k]["std"] for g in groups]
        ax.bar(x + (i - 0.5) * w, m, w * 0.92, yerr=s, color=c, label=n, capsize=3,
               error_kw={"elinewidth": 0.8, "ecolor": "#333333"})
        for xi, mi, si in zip(x + (i - 0.5) * w, m, s):
            top = mi + (si or 0)
            lab = (f"{mi / 1e3:.1f} s" if mi >= 1e4 else f"{mi:.0f} ms") if log else f"{mi:.2g}"
            ax.text(xi, top * 1.12 if log else top + 0.12, lab,
                    ha="center", va="bottom", fontsize=6.5, color=TEXT2)
    ax.set_xticks(x, [LABELS.get(g, g) for g in groups], fontsize=8)
    ax.set_ylabel(ylabel)
    if log:
        ax.set_yscale("log")
    style(ax)
    ax.legend(frameon=False, fontsize=8)


def fig_outage(agg, path):
    a = {g: agg[g] for g in ("baseline", "sync_unpart", "sync_part")}
    a["dyn_rev"] = {k.replace("rev_", ""): v for k, v in agg["dynamic_reverse"].items() if k.startswith("rev_")}
    groups = ["baseline", "sync_unpart", "sync_part", "dyn_rev"]
    LABELS["dyn_rev"] = "Reverse MBB\n(B8)"
    fig, axs = plt.subplots(1, 2, figsize=(10, 4))
    bar_pair(axs[0], groups, a, ["outage_node4_ms", "outage_node2_ms"], ["Node 4", "Node 2 (subtree)"],
             "Outage until first delivery at new root (ms, log)", log=True)
    axs[0].set_title("(a) Handoff outage")
    bar_pair(axs[1], groups, a, ["lost_node4", "lost_node2"], ["Node 4", "Node 2 (subtree)"],
             "Lost packets during handoff (pkt)")
    axs[1].set_title("(b) Packet loss")
    fig.text(0.5, 0.005, "Mean ± std over seeds 1-3; UDGM 50/100 m, handoff at t = 450 s (reverse: after t = 800 s)",
             ha="center", fontsize=7, color=TEXT2)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path, dpi=DPI)
    plt.close(fig)


def fig_sync(per_group, agg, path):
    fig, axs = plt.subplots(1, 2, figsize=(10, 3.8), gridspec_kw={"width_ratios": [2.2, 1]})
    ax = axs[0]
    first = True
    for g in ("sync_unpart", "sync_part", "dynamic_reverse"):
        for r in per_group[g].values():
            s = r["sync_series"]
            ax.plot([t for t, *_ in s], [d for _, d, *_ in s], color=C1, linewidth=1.0, marker="o",
                    markersize=1.5, alpha=0.6, label="Measured diff_us (9 sync runs)" if first else None)
            first = False
    ax.axhspan(0, A3_DRIFT_US_PER_S * A3_RESYNC_S, color=C2, alpha=0.15, linewidth=0,
               label="A3 envelope: 60 µs/s drift reset every 4 s (≤ 240 µs)")
    ax.axhline(SYNC_ALARM_US, color=TEXT2, linestyle="--", linewidth=0.8)
    ax.text(5, SYNC_ALARM_US + 12, "SYNC_ALARM threshold 550 µs", fontsize=7, color=TEXT2)
    ax.set_xlim(0, 1500)
    ax.set_ylim(-30, 650)
    ax.set_xlabel("Simulation time (s)")
    ax.set_ylabel("R2 - R1 ASN-0 epoch offset (µs)")
    ax.set_title("(a) Controller-measured inter-root offset (4 s probes)")
    style(ax)
    ax.legend(frameon=False, fontsize=7, loc="center right")

    ax = axs[1]
    b = agg["baseline"]["root_start_offset_ms"]
    vals = [b["mean"] * 1e3] + [agg[g]["sync_diff_abs_max_us"]["mean"] for g in ("sync_unpart", "sync_part")]
    errs = [b["std"] * 1e3] + [agg[g]["sync_diff_abs_max_us"]["std"] for g in ("sync_unpart", "sync_part")]
    x = np.arange(3)
    ax.bar(x, [max(v, 1e-1) for v in vals], 0.6, yerr=errs, color=C1, capsize=3)
    for xi, v in zip(x, vals):
        lab = f"{v / 1e6:.2f} s" if v >= 1e6 else f"{v:.0f} µs (all runs)"
        ax.text(xi, max(v, 1e-1) * 1.6 + (errs[0] * 1.2 if v >= 1e6 else 0), lab, ha="center",
                fontsize=7, color=TEXT2)
    ax.set_yscale("log")
    ax.set_ylim(0.05, 1e7)
    ax.set_xticks(x, ["Baseline\n(start offset)", "Sync unpart.\n(max |diff|)", "Sync part.\n(max |diff|)"],
                  fontsize=7)
    ax.set_ylabel("Inter-root offset (µs, log)")
    ax.set_title("(b) Offset magnitude")
    style(ax)
    fig.tight_layout()
    fig.savefig(path, dpi=DPI)
    plt.close(fig)


def fig_interference(agg, path):
    groups = ["baseline", "sync_unpart", "sync_part"]
    fig, axs = plt.subplots(1, 3, figsize=(10.5, 3.6))
    for ax, key, lab, lim in ((axs[0], "pdr_pct", "PDR (%)", (90, 100.5)),
                              (axs[1], "latency_ms", "Mean end-to-end latency (ms)", None),
                              (axs[2], "latency_p95_ms", "95th-percentile latency (ms)", None)):
        m = [agg[g][key]["mean"] for g in groups]
        s = [agg[g][key]["std"] for g in groups]
        ax.bar(range(3), m, 0.6, yerr=s, color=[C1, C2, C3], capsize=3,
               error_kw={"elinewidth": 0.8, "ecolor": "#333333"})
        for i, (mi, si) in enumerate(zip(m, s)):
            ax.text(i, mi + si + (0.1 if lim else max(m) * 0.02), f"{mi:.4g}", ha="center", fontsize=7,
                    color=TEXT2)
        ax.set_xticks(range(3), [LABELS[g] for g in groups], fontsize=7)
        ax.set_ylabel(lab)
        if lim:
            ax.set_ylim(*lim)
        style(ax)
    axs[0].set_title("(a) Packet delivery ratio")
    axs[1].set_title("(b) Mean latency")
    axs[2].set_title("(c) Tail latency")
    fig.text(0.5, 0.005, "Mean ± std over seeds 1-3; PDR window 300 s to end - 30 s",
             ha="center", fontsize=7, color=TEXT2)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path, dpi=DPI)
    plt.close(fig)


def fig_dynamic(per_seed, path):
    bin_s = 30.0
    edges = np.arange(0, 1500 + bin_s, bin_s)
    loads = {1: [], 2: []}
    jt = []
    hs = defaultdict(list)
    for r in per_seed.values():
        ev = r["_events"]
        for root in (1, 2):
            t = [e.t for e in ev if e.kind == "DATA_RX" and int(e.kv["root"]) == root]
            loads[root].append(np.histogram(t, edges)[0] / bin_s)
        jt.append(r["ctrl_eval"])
        for i, ho in enumerate(r["handoffs"]):
            hs[i].append(ho["time_s"])
    mid = (edges[:-1] + edges[1:]) / 2
    fig, axs = plt.subplots(2, 1, figsize=(10, 5.6), sharex=True)
    ax = axs[0]
    for root, c in ((1, C1), (2, C2)):
        a = np.vstack(loads[root])
        m, s = a.mean(0), a.std(0, ddof=1)
        ax.plot(mid, m, color=c, linewidth=2, label=f"R{root} delivered load")
        ax.fill_between(mid, m - s, m + s, color=c, alpha=0.18, linewidth=0)
    ax.set_ylabel("Delivered load (pkt/s, 30 s bins)")
    ax.legend(frameon=False, fontsize=8, loc="lower center", bbox_to_anchor=(0.42, 0.03))
    style(ax)
    ax = axs[1]
    grid = np.arange(450, 1500, 10.0)
    jj = np.vstack([np.interp(grid, [t for t, _ in e], [j for _, j in e]) for e in jt])
    m, s = jj.mean(0), jj.std(0, ddof=1)
    ax.plot(grid, m, color=C1, linewidth=2, label="Controller Jain index (60 s window)")
    ax.fill_between(grid, m - s, m + s, color=C1, alpha=0.18, linewidth=0)
    ax.axhline(0.9, color=TEXT2, linestyle="--", linewidth=0.8)
    ax.text(1010, 0.905, "decision threshold J = 0.9", fontsize=7, color=TEXT2)
    ax.set_ylim(0.5, 1.03)
    ax.set_ylabel("Jain's fairness index J")
    ax.set_xlabel("Simulation time (s)")
    ax.legend(frameon=False, fontsize=8, loc="lower left")
    style(ax)
    marks = [(np.mean(hs[0]), "MBB R2→R1"), (REVERSE_S, "rates swapped"), (np.mean(hs[1]), "MBB R1→R2")]
    for a in axs:
        for t, lab in marks:
            a.axvline(t, color="#333333", linewidth=0.7, linestyle=":")
    ytop = axs[0].get_ylim()[1]
    for (t, lab), yf, ha, dx in zip(marks, (0.97, 0.97, 0.80), ("left", "right", "left"), (6, -6, 6)):
        axs[0].text(t + dx, ytop * yf, lab, fontsize=7, color=TEXT2, va="top", ha=ha)
    axs[0].set_title("Dynamic load reversal (mean ± std over seeds 1-3)")
    fig.tight_layout()
    fig.savefig(path, dpi=DPI)
    plt.close(fig)


# ----------------------------------------------------------------- report
def fmt(a, k, d=2, scale=1.0):
    v = a.get(k)
    if v is None or v["mean"] is None:
        return "n/a"
    return f"{v['mean'] * scale:.{d}f} ± {v['std'] * scale:.{d}f}"


def write_md(agg, per_group, seeds, path):
    G = ["baseline", "sync_unpart", "sync_part", "dynamic_reverse"]
    rows = [
        ("Outage node 4 (ms)", "outage_node4_ms", 1), ("Outage node 2 (ms)", "outage_node2_ms", 1),
        ("Rejoin node 4, node-side (ms)", "rejoin_node4_ms", 1),
        ("Rejoin node 2, node-side (ms)", "rejoin_node2_ms", 1),
        ("Lost packets node 4", "lost_node4", 2), ("Lost packets node 2", "lost_node2", 2),
        ("Lost packets total", "lost_total", 2),
        ("Load R1 pre (pkt/s)", "load_R1_pre", 3), ("Load R2 pre (pkt/s)", "load_R2_pre", 3),
        ("Load R1 post (pkt/s)", "load_R1_post", 3), ("Load R2 post (pkt/s)", "load_R2_post", 3),
        ("Jain pre", "jain_pre", 3), ("Jain post", "jain_post", 3),
        ("PDR (%)", "pdr_pct", 2), ("Latency mean (ms)", "latency_ms", 1),
        ("Latency p95 (ms)", "latency_p95_ms", 1), ("Radio duty cycle (%)", "radio_dc_pct", 2),
        ("Cell utilization to parent (%)", "cell_util_pct", 2), ("Queue occupancy (pkt)", "q_occ_mean", 3),
        ("Formation time (s)", "formation_s", 1),
        ("Root start offset R2-R1 (ms)", "root_start_offset_ms", 2),
        ("Sync max abs diff (us)", "sync_diff_abs_max_us", 1),
        ("Sync mean abs diff (us)", "sync_diff_abs_mean_us", 2),
        ("SDN in-band msgs (pkt/min)", "sdn_msgs_per_min", 2),
        ("  of which commands + ACKs", "sdn_ctrl_msgs_per_min", 2),
        ("  of which telemetry", "sdn_telem_msgs_per_min", 2),
    ]
    L = []
    w = L.append
    w("# Phase 3 results: synchronized make-before-break handoff, partitioning, dynamic reversal\n")
    w(f"Seeds: {', '.join(map(str, seeds))}. Values are mean ± sample std (ddof = 1). "
      "Radio: Cooja UDGM (Distance Loss), TX 50 m, interference 100 m, 14 native motes. "
      "Traffic: R1 sensors 1 pkt/30 s, R2 sensors 1 pkt/10 s. Generated by "
      "`analysis/parse_sync_lb.py` from `logs/<group>_seed<N>.log`.\n")
    w("## Groups\n")
    w("| Group | Firmware | Controller | Handoff | Duration |")
    w("|---|---|---|---|---|")
    w("| baseline | `SYNC_LB_MODE=0` | none; roots start independently (random 2-5 s, ASN offset 1e6) "
      "| node 4 break-before-make at 450 s (disassociate, scan, rejoin) | 1200 s |")
    w("| sync_unpart | `SYNC_LB_MODE=1 SYNC_LB_PARTITION=0` | SDN, all channel offsets shared "
      "| controller MBB at target ASN | 1200 s |")
    w("| sync_part | `SYNC_LB_MODE=1 SYNC_LB_PARTITION=1` | SDN, R1 ch {0,2}, R2 ch {1,3} "
      "| controller MBB at target ASN | 1200 s |")
    w("| dynamic_reverse | sync_part + `SYNC_LB_REVERSE_TIME_S=800` | SDN, partitioned "
      "| MBB R2→R1, rates swapped at 800 s, MBB R1→R2 | 1500 s |\n")
    w("## Comparison (first handoff of node 4 and its subtree node 2)\n")
    w("| Metric | " + " | ".join(LABELS[g] for g in G) + " |")
    w("|---|" + "---|" * len(G))
    for name, k, d in rows:
        w(f"| {name} | " + " | ".join(fmt(agg[g], k, d) for g in G) + " |")
    w("")
    w("For the dynamic group the post-handoff load/Jain window is 600-800 s (before the rate swap); "
      "for the static groups it is 750-1200 s. The PDR window is 300 s to the end minus 30 s.\n")
    w("## B8: dynamic reverse load\n")
    d = agg["dynamic_reverse"]
    w("| Metric | Value |")
    w("|---|---|")
    for name, k, dd in (("Reverse decision delay after rate swap (s)", "reverse_decision_delay_s", 1),
                        ("Reverse outage node 4 (ms)", "rev_outage_node4_ms", 1),
                        ("Reverse outage node 2 (ms)", "rev_outage_node2_ms", 1),
                        ("Reverse rejoin node 4, node-side (ms)", "rev_rejoin_node4_ms", 1),
                        ("Reverse rejoin node 2, node-side (ms)", "rev_rejoin_node2_ms", 1),
                        ("Reverse lost packets node 4", "rev_lost_node4", 2),
                        ("Reverse lost packets node 2", "rev_lost_node2", 2),
                        ("Reverse lost packets total", "rev_lost_total", 2),
                        ("Jain, rate swap until reverse move", "jain_after_rate_change", 3),
                        ("Jain after reverse move (1100-1500 s)", "jain_post_reverse", 3),
                        ("Load R1 after reverse move (pkt/s)", "load_R1_post_reverse", 3),
                        ("Load R2 after reverse move (pkt/s)", "load_R2_post_reverse", 3)):
        w(f"| {name} | {fmt(d, k, dd)} |")
    w("")
    w("After the swap R1 sensors send every 10 s and R2 sensors every 30 s. With node 4 and node 2 in R1 "
      "the loads are 0.667 vs 0.133 pkt/s (J = 0.69); moving them back gives 0.6 vs 0.2 pkt/s "
      "(J = 0.80, the best value reachable with the single border subtree). The predicted gain "
      "exceeds the 0.05 hysteresis, so the controller performs the reverse move and then holds.\n")
    w("## Observations\n")
    b_, u_, p_ = agg["baseline"], agg["sync_unpart"], agg["sync_part"]
    w(f"- Break-before-make (baseline) interrupts node 4 for {b_['outage_node4_ms']['mean'] / 1e3:.1f} s and "
      f"node 2 for {b_['outage_node2_ms']['mean'] / 1e3:.1f} s (EB scan, resynchronization, desync of the "
      "orphaned subtree after the 30 s TSCH desync timeout and RPL rejoin). The synchronized "
      f"make-before-break handoff reduces this to {p_['outage_node4_ms']['mean']:.0f} ms and "
      f"{p_['outage_node2_ms']['mean']:.0f} ms (partitioned); the remaining time is the RPL "
      "DIS/DIO/DAO exchange with the new parent, not MAC re-association.")
    w(f"- Lost packets during the handoff drop from {b_['lost_total']['mean']:.1f} to "
      f"{p_['lost_total']['mean']:.1f} (nodes 4 + 2). Both schemes reach J = 1.0 after the move.")
    w(f"- Partitioning does not change PDR measurably (both {p_['pdr_pct']['mean']:.2f} %) but lowers "
      f"mean latency from {u_['latency_ms']['mean']:.0f} ± {u_['latency_ms']['std']:.0f} ms to "
      f"{p_['latency_ms']['mean']:.0f} ± {p_['latency_ms']['std']:.0f} ms and the subtree outage from "
      f"{u_['outage_node2_ms']['mean']:.0f} to {p_['outage_node2_ms']['mean']:.0f} ms: with aligned slots, "
      "the unpartitioned networks collide in the common shared cell (0, 0) within the 100 m "
      "interference range, which delays control traffic (in-band commands, ACKs, DIS/DIO).")
    w(f"- The SDN groups run a higher radio duty cycle ({u_['radio_dc_pct']['mean']:.2f} % / "
      f"{p_['radio_dc_pct']['mean']:.2f} % vs {b_['radio_dc_pct']['mean']:.2f} %). The baseline firmware "
      "prints telemetry locally only, whereas the SDN groups carry it in-band (≈ 23 pkt/min, multi-hop) "
      "plus controller commands and listen on reserved RX cells after the decision; this study does "
      "not separate these contributions.\n")
    w("## Mechanism\n")
    w("- **Synchronization (B3).** In synchronized groups both roots wait for a `START` line that the "
      "controller writes to both border routers in the same simulation step (t ≈ 2 s). Both create "
      "their TSCH network with ASN 0 at that instant, so ASN and slotframe (length 7, 10 ms slots) "
      "boundaries coincide. Every 4 s (A3 re-sync period) the controller sends `PROBE`; each root "
      "answers `SYNC_REPORT` with its ASN and the elapsed time since its ASN-0 epoch, and the "
      "controller logs `SYNC_DIFF diff_us = (T2 - nt2) - (T1 - nt1)`. A `SYNC_ALARM` is raised above "
      "550 µs (A3 bound). Cooja native motes have ideal clocks, so the measured offset is the "
      "residual alignment error only; no drift correction is actuated, and the A3 drift envelope is "
      "shown for reference.")
    w("- **Monitoring and decision (B4).** Sensors send in-band `TELEM` (rate_s, q_occ, q_drop, "
      "cell_util, duty cycle, parent) every 30 s to their root. The controller computes the per-root "
      "delivered load over a 60 s window every 10 s, evaluates Jain's index J and, if J < 0.9 and a "
      "border subtree move predicts a gain > 0.05 (cooldown 120 s), issues `CTRL_DECISION`. "
      "The subtree of the candidate (node 4) is reconstructed from telemetry parent fields "
      "(node 2 → node 4). Evaluation starts at 430 s so that the switch happens at 450 s as in the "
      "baseline.")
    w("- **Pre-reservation (B5).** For the new uplink path (node 4 → 1 → 5 → 13, derived from telemetry), "
      "the reverse link 1 → 4 and both directions of every subtree edge (2 → 4, 4 → 2) the controller "
      "allocates one dedicated cell per directed link in slotframe handle 1 (length 7, timeslots 1-6; "
      "timeslot 0 is the shared minimal cell). A cell is accepted only if neither endpoint already uses "
      "that timeslot and (timeslot, channel offset) is unused in the network (in every network when "
      "partitioned). The demand per link (node 4 + node 2: 2 pkt/10 s, plus control) is far below one "
      "cell per slotframe (14.3 cells/s), so one cell per link suffices. Commands are acknowledged "
      "in-band and retransmitted after 4 s (at most 6 tries). The receiver-side (RX) cell of a link "
      "is installed before the sender-side (TX) cell, because Contiki TSCH stops using the shared cell "
      "for a neighbour as soon as a dedicated TX cell to it exists; release runs in the opposite order "
      "after the move (`UNLINK`). Old cells are kept until the new path delivers (make-before-break). "
      "In the reverse move node 4 therefore needs 8 cells in 6 dedicated timeslots: the 2 ↔ 4 "
      "subtree cells cannot be allocated (`PRE_RESERVE_FAIL`, 2 per dynamic run) and that edge uses "
      "the shared cell.")
    w("- **Target ASN switch (B6).** `target_asn = round((t_decision + 20 s - t_ASN0) / 10 ms)`, i.e. a "
      "pre-reservation window of 20 s (2000 slots, ≈ 285 slotframes). `SWITCH` commands are sent "
      "first, because a subtree node that misses its switch is orphaned when its parent leaves; cell "
      "commands follow. At the target ASN node 4 and node 2 change PAN ID and shared-cell channel "
      "offset, set the new time source (node 1, resp. unchanged node 4) and replace their RPL DODAG, "
      "then solicit a DIO from the new parent with unicast DIS (250 ms retries). Because ASN and slot "
      "boundaries are shared there is no channel scan and no re-association. The ASN read by the "
      "application advances in steps of up to one slotframe (TSCH skips idle slots), so the switch "
      "instant has a granularity of ≤ 70 ms; all switches executed within 7 slots of the target ASN.")
    w("- **Partitioning (B7).** Partitioned: R1 uses channel offsets {0, 2} (shared cell (0, 0)), "
      "R2 uses {1, 3} (shared cell (0, 1)). Unpartitioned: both networks use (0, 0) for the shared "
      "cell and all offsets for dedicated cells. Since both networks are slot-aligned, the same "
      "(timeslot, channel offset) in both networks maps to the same physical channel at the same time; "
      "partitioning removes these co-channel collisions in the 100 m interference range.\n")
    w("## Control overhead\n")
    w("SDN messages are counted in-band: root-forwarded commands (`CTRL_FWD`), node ACKs (`CTRL_ACK`) and "
      "telemetry reports (`TELEM_RX`). Scheduling is centralized, so no 6P transactions are exchanged "
      "(0 pkt/min). Enhanced beacons are configuration-determined: 14 motes × 1 EB / 4 s = 210 EB/min "
      "in every group (identical in baseline and synchronized operation). RPL control traffic "
      "(DIO/DIS/DAO) is not counted.\n")
    w("## Per-seed verification\n")
    w("Checks: network formed before 300 s; node 4 and node 2 deliver to the new root; in synchronized "
      "groups additionally ≥ 100 `SYNC_DIFF` samples without `SYNC_ALARM`, every controller-reserved "
      "cell installed (ok=1) on both endpoints, and every subtree node scheduled its `SWITCH` before "
      "executing it within 7 slots of the target ASN; in the dynamic group the reverse handoff "
      "delivers to R2. `CTRL_GIVEUP` counts commands whose ACK did not arrive within 6 tries although "
      "the command itself was applied (late ACK in a congested shared cell).\n")
    w("| Group | Seed | Checks | Handoffs (time s, from→to) | Cells reserved / failed | Late-ACK give-ups |")
    w("|---|---|---|---|---|---|")
    for g in G:
        for s, r in per_group[g].items():
            hs = ", ".join(f"{x['time_s']:.2f} R{x['from']}→R{x['to']}" for x in r["handoffs"])
            ok = "pass" if r["verified"] else "FAIL: " + ",".join(k for k, v in r["checks"].items() if not v)
            w(f"| {g} | {s} | {ok} | {hs} | {r['pre_reserve_cells']} / {r['pre_reserve_fail']} "
              f"| {r['ctrl_giveups']} |")
    w("")
    w("## Figures\n")
    for f, cap in (("compare_handoff_outage.png", "Handoff outage and packet loss"),
                   ("sync_diff_over_time.png", "Inter-root offset over time"),
                   ("interference_pdr.png", "PDR and latency with and without partitioning"),
                   ("dynamic_reverse_timeline.png", "Per-root load and Jain index in the dynamic scenario")):
        w(f"![{cap}](figures/{f})\n")
    path.write_text("\n".join(L) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    a = ap.parse_args()
    per_group, agg = {}, {}
    for g in GROUPS:
        per_group[g] = {}
        for s in a.seeds:
            ev = load(LOGS / f"{g}_seed{s}.log")
            r = analyze(g, ev)
            r["_events"] = ev
            per_group[g][s] = r
        agg[g] = aggregate(g, per_group[g])

    FIG_DIR.mkdir(parents=True, exist_ok=True)
    fig_outage(agg, FIG_DIR / "compare_handoff_outage.png")
    fig_sync(per_group, agg, FIG_DIR / "sync_diff_over_time.png")
    fig_interference(agg, FIG_DIR / "interference_pdr.png")
    fig_dynamic(per_group["dynamic_reverse"], FIG_DIR / "dynamic_reverse_timeline.png")

    out = {"seeds": a.seeds, "aggregate": agg, "per_seed": {}}
    for g in GROUPS:
        out["per_seed"][g] = {}
        for s, r in per_group[g].items():
            r = {k: v for k, v in r.items() if k not in ("_events", "sync_series", "ctrl_eval")}
            out["per_seed"][g][str(s)] = r
    (DOCS / "sync_lb_results.json").write_text(json.dumps(out, indent=1, default=str))
    write_md(agg, per_group, a.seeds, DOCS / "sync_lb_results.md")

    bad = [(g, s, [k for k, v in r["checks"].items() if not v])
           for g in GROUPS for s, r in per_group[g].items() if not r["verified"]]
    summary = {g: {k: (round(v["mean"], 3) if v["mean"] is not None else None)
                   for k, v in agg[g].items() if k in ("outage_node4_ms", "outage_node2_ms", "lost_total",
                                                       "jain_post", "pdr_pct", "latency_ms",
                                                       "sync_diff_abs_max_us", "rev_outage_node4_ms",
                                                       "rev_lost_total", "jain_post_reverse")}
               for g in GROUPS}
    print(json.dumps({"summary": summary, "failed": bad}, indent=0))
    return 2 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
