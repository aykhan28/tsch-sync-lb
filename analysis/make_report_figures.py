#!/usr/bin/env python3
"""Regenerate the ten report figures at print size from the stored results.

Inputs (read-only, never rewritten):
  docs/analytical_results.json   A1-A4 analytical model results
  docs/baseline_results.json     phase-2 baseline study (windows, seeds)
  docs/sync_lb_results.json      phase-3 BBM / sync-MBB / dynamic-reverse study
  scenarios/topology.py          static mote positions and radio ranges

Output: docs/figures/*.png (300 DPI).

Every figure is drawn at the physical width it occupies in the report
(\\linewidth of the A4 single-column layout, 6.7 in), so fonts keep their
nominal size (9-11 pt) on paper and no down-scaling is applied when the PDF
is typeset. No simulation is run and no log file is read: curves for A3/A4
are the closed-form models whose parameters are stored in the JSON, and the
simulation figures plot the stored per-seed values and their aggregates
(mean +- sample std over seeds 1-3).

Usage: ./.venv/bin/python analysis/make_report_figures.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
FIG_DIR = DOCS / "figures"
sys.path.insert(0, str(ROOT / "scenarios"))
sys.path.insert(0, str(ROOT / "analysis"))
import topology as topo  # noqa: E402
from parse_sync_lb import (A3_DRIFT_US_PER_S, A3_RESYNC_S, DYN_POST1_S,  # noqa: E402
                           DYN_POST2_S, PRE_WINDOW_S, REVERSE_S, SYNC_ALARM_US)

DPI = 300
W = 6.7                      # report \linewidth in inches (A4, 56 pt side margins)

# Validated categorical slots 1..3 (light surface) and text inks
C1, C2, C3 = "#257de0", "#f47230", "#00b894"
TEXT1, TEXT2 = "#191919", "#666666"
GRID = "#e3e3e3"

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.5,
    "axes.titlesize": 10,
    "axes.titleweight": "bold",
    "axes.labelsize": 10,
    "axes.labelcolor": TEXT1,
    "axes.edgecolor": "#444444",
    "axes.linewidth": 0.8,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "xtick.color": TEXT1,
    "ytick.color": TEXT1,
    "legend.fontsize": 9,
    "legend.frameon": False,
    "lines.linewidth": 2.0,
    "figure.dpi": 100,
    "savefig.dpi": DPI,
    "figure.constrained_layout.use": True,
    "figure.constrained_layout.h_pad": 0.04,
    "figure.constrained_layout.w_pad": 0.04,
})


def load(name: str) -> dict:
    return json.loads((DOCS / name).read_text(encoding="utf-8"))


def style(ax, grid_axis="y"):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    if grid_axis:
        ax.grid(axis=grid_axis, color=GRID, linewidth=0.7)
    ax.set_axisbelow(True)


def save(fig, name: str) -> None:
    fig.savefig(FIG_DIR / name, dpi=DPI, bbox_inches="tight", pad_inches=0.03, facecolor="white")
    plt.close(fig)
    print(f"wrote docs/figures/{name}")


# ----------------------------------------------------------------- A1
def fig_a1(an: dict) -> None:
    a1 = an["A1"]
    bits = np.array([int(b) for b in a1["bits"]])
    fs, fc, f0, f1 = 1000, 4.0, 2.0, 4.0
    t = np.arange(len(bits) * fs) / fs
    b_t = np.repeat(bits, fs)
    sigs = [
        ("Data bits", np.append(bits, bits[-1]), True),
        ("ASK / OOK: carrier on for 1, off for 0", b_t * np.sin(2 * np.pi * fc * t), False),
        (f"FSK: f0 = {f0:g}/Tb for 0, f1 = {f1:g}/Tb for 1",
         np.sin(2 * np.pi * np.where(b_t == 1, f1, f0) * t), False),
        ("BPSK: phase 0 for 1, phase π for 0", np.sin(2 * np.pi * fc * t + np.pi * (1 - b_t)), False),
    ]
    fig, axes = plt.subplots(4, 1, figsize=(W, 4.9), sharex=True)
    for ax, (title, sig, is_bits) in zip(axes, sigs):
        if is_bits:
            ax.step(np.arange(len(bits) + 1), sig, where="post", color=TEXT1, lw=2.4)
            ax.set_ylim(-0.25, 1.55)
            ax.set_yticks([0, 1])
            for k, b in enumerate(bits):
                ax.text(k + 0.5, 1.18, f"bit {k}: {b}", ha="center", va="bottom", fontsize=9.5,
                        weight="bold", color=TEXT1)
        else:
            ax.plot(t, sig, color=C1, lw=1.6)
            ax.set_ylim(-1.35, 1.35)
            ax.set_yticks([-1, 0, 1])
        for k in range(len(bits) + 1):
            ax.axvline(k, color=TEXT2, ls="--", lw=1.0, zorder=0)
        ax.set_title(title, loc="left", fontsize=9.5, pad=3)
        style(ax, grid_axis=None)
    axes[0].set_ylabel("Level")
    for ax in axes[1:]:
        ax.set_ylabel("Amplitude")
    axes[-1].set_xlim(0, len(bits))
    axes[-1].set_xticks(range(len(bits) + 1))
    axes[-1].set_xlabel("Time (bit periods $T_b$)")
    fig.align_ylabels(axes)
    save(fig, "a1_modulation_0101.png")

    fig, axes = plt.subplots(2, 1, figsize=(W, 3.5), sharex=True)
    panels = [(a1["symbol_value_lsb_first_802154"], C1,
               f"Symbol {a1['symbol_value_lsb_first_802154']} (802.15.4 LSB-first: b0..b3 = 0,1,0,1)"),
              (a1["symbol_value_msb_first"], C2,
               f"Symbol {a1['symbol_value_msb_first']} (MSB-first reading of 0101)")]
    for ax, (sym, color, title) in zip(axes, panels):
        chips = np.array([int(c) for c in a1[f"chips_symbol_{sym}"]])
        ax.step(np.arange(33), np.append(chips, chips[-1]), where="post", color=color, lw=2.0)
        for k, c in enumerate(chips):
            ax.text(k + 0.5, 1.12, str(c), ha="center", va="bottom", fontsize=9, family="DejaVu Sans Mono",
                    color=TEXT1)
        for k in range(0, 33, 4):
            ax.axvline(k, color=TEXT2, ls="--", lw=0.9, zorder=0)
        for k in range(33):
            ax.axvline(k, color=GRID, lw=0.6, zorder=0)
        ax.set_ylim(-0.2, 1.6)
        ax.set_yticks([0, 1])
        ax.set_ylabel("Chip")
        ax.set_title(title, loc="left", fontsize=9.5, pad=3)
        style(ax, grid_axis=None)
    axes[-1].set_xlim(0, 32)
    axes[-1].set_xticks(range(0, 33, 4))
    axes[-1].set_xlabel("Chip index $c_0 \\ldots c_{31}$ (dashed: 4-chip groups, $T_c$ = 0.5 µs)")
    save(fig, "a1_chip_sequences.png")


# ----------------------------------------------------------------- A2
def fig_a2(an: dict) -> None:
    a2 = an["A2"]
    ts = a2["timing_us"]
    tx_air = a2["max_frame_airtime_us"]
    tx_end, ack_start = a2["tx_end_us"], a2["ack_start_us"]
    lw0, lw1 = a2["ack_listen_window_us"]
    eack = a2["ack_airtime_us"]["enh_ack_17B"]
    eack_end = a2["slot_end_after_ack_us"]["enh_ack_17B"]
    margin = a2["remaining_margin_us"]["enh_ack_17B"]
    max_ack_end = a2["slot_end_after_ack_us"]["max_ack_bound"]
    slot = ts["TimeslotLength"]

    fig, ax = plt.subplots(figsize=(W, 3.5))
    Y = {"TX": 3.0, "RX": 1.75, "Guard": 0.45}
    h = 0.42

    def bar(y, x0, length, color, text=None, tcolor=TEXT1, hatch=None):
        ax.broken_barh([(x0, length)], (y - h / 2, h), facecolors=color, edgecolor=TEXT1, lw=0.8, hatch=hatch)
        if text:
            ax.text(x0 + length / 2, y, text, ha="center", va="center", fontsize=9, color=tcolor)

    def dim(x0, x1, y, text):
        ax.annotate("", xy=(x0, y), xytext=(x1, y), arrowprops=dict(arrowstyle="<->", lw=1.0, color=TEXT1,
                                                                    shrinkA=0, shrinkB=0))
        ax.text((x0 + x1) / 2, y + 0.07, text, ha="center", va="bottom", fontsize=9, color=TEXT1)

    # transmitter
    bar(Y["TX"], ts["CCAOffset"], ts["CCA"], "#f2a600")
    ax.text(ts["CCAOffset"] + ts["CCA"], Y["TX"] + h / 2 + 0.06, "CCA", ha="right", va="bottom", fontsize=9)
    bar(Y["TX"], ts["TxOffset"], tx_air, C1, f"TX frame (127 B): {tx_air} µs", tcolor="white")
    bar(Y["TX"], lw0, lw1 - lw0, "#ec4647")
    ax.text((lw0 + lw1) / 2, Y["TX"] + h / 2 + 0.06, f"TsAckWait {ts['AckWait']} µs", ha="center",
            va="bottom", fontsize=9)
    dim(80, ts["TxOffset"] - 80, 3.85, f"TsTxOffset\n{ts['TxOffset']} µs")
    dim(tx_end, ack_start, 3.85, f"TsTxAckDelay\n{ts['TxAckDelay']} µs")

    # receiver
    bar(Y["RX"], ts["TxOffset"], tx_air, "#b6d5f8", "RX frame")
    bar(Y["RX"], ack_start, eack, "#6a4ce2")
    ax.text(ack_start + eack / 2, Y["RX"] + h / 2 + 0.06, f"Enh-ACK {eack} µs", ha="center", va="bottom",
            fontsize=9)
    ax.broken_barh([(ack_start, max_ack_end - ack_start)], (Y["RX"] - h / 2 - 0.2, 0.09),
                   facecolors="#9887ef", edgecolor="none")
    ax.text(slot - 120, Y["RX"] - h / 2 - 0.26,
            f"MaxAck bound {ts['MaxAck']} µs → ends at {max_ack_end} µs", ha="right", va="top", fontsize=9,
            color=TEXT2)
    dim(eack_end, slot, Y["RX"] + h / 2 + 0.45, f"margin {margin} µs")

    # receiver guard
    rx_off = ts["RxOffset"]
    bar(Y["Guard"], rx_off, ts["RxWait"], "#7fd8c3")
    ax.text(rx_off + ts["RxWait"] + 120, Y["Guard"],
            f"TsRxWait {ts['RxWait']} µs = ±{ts['RxWait'] // 2} µs guard around TsTxOffset\n"
            f"(receiver starts listening at TsRxOffset = {rx_off} µs)",
            ha="left", va="center", fontsize=9)

    for x in (0, slot):
        ax.axvline(x, color=TEXT1, lw=1.6)
    ax.axvline(ts["TxOffset"], color=TEXT2, ls="--", lw=0.9, zorder=0)
    ax.set_xlim(-150, slot + 150)
    ax.set_ylim(-0.05, 4.55)
    ax.set_yticks(list(Y.values()), ["Transmitter", "Receiver", "RX guard"])
    ax.set_xticks(range(0, slot + 1, 1000))
    ax.set_xlabel("Time from timeslot start (µs)")
    style(ax, grid_axis="x")
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)
    save(fig, "a2_timeslot.png")


# ----------------------------------------------------------------- A3
def fig_a3(an: dict) -> None:
    a3 = an["A3"]
    drift = a3["relative_drift_us_per_s"]
    d1, t1 = a3["def1_threshold_us_TsRxWait_over_2"], a3["def1_max_time_s"]
    d2, t2 = a3["def2_threshold_us_half_of_one_sided"], a3["def2_max_time_s"]
    per = a3["recommended_resync_period_s"]
    t = np.linspace(0, 20, 2001)

    fig, ax = plt.subplots(figsize=(W, 3.3))
    ax.plot(t, drift * t, color=C1, lw=2.2, label=f"No re-sync: worst-case offset {drift:g} µs/s (2 × 30 ppm)")
    ax.plot(t, drift * np.mod(t, per), color=C3, lw=1.8,
            label=f"Controller re-sync every {per} s (offset ≤ {a3['offset_at_resync_us']:g} µs)")
    box = dict(facecolor="white", edgecolor="none", pad=1.0)
    for y, tt, name, x, ha, dy, va in ((d1, t1, "D1 = TsRxWait/2", 0.2, "left", 25, "bottom"),
                                       (d2, t2, "D2 = half of one-sided guard", 19.8, "right", -25, "top")):
        ax.axhline(y, color=C2, ls="--", lw=1.4)
        ax.plot([tt], [y], "o", color=C2, ms=6, zorder=4)
        sep = "\n" if ha == "right" else " "
        ax.text(x, y + dy, f"{name} = {y:g} µs{sep}(reached at t = {tt:.2f} s)", ha=ha, va=va,
                fontsize=9, color=TEXT1, bbox=box, zorder=3)
    ax.axvline(per, color=TEXT2, ls=":", lw=1.2)
    ax.text(per + 0.15, 1330, f"re-sync period {per} s", ha="left", va="top", fontsize=9, color=TEXT2, bbox=box)
    ax.set_xlim(0, 20)
    ax.set_ylim(0, 1350)
    ax.set_xticks(range(0, 21, 2))
    ax.set_xlabel("Time since last synchronization (s)")
    ax.set_ylabel("Inter-root offset (µs)")
    style(ax, grid_axis="both")
    fig.legend(loc="outside lower center", ncol=1)
    save(fig, "a3_sync_drift.png")


# ----------------------------------------------------------------- A4
def fig_a4(an: dict) -> None:
    a4 = an["A4"]
    ts, nj, n6p = a4["T_slot_s"], a4["N_JOIN"], a4["N_6P"]

    def unsync(t_eb, n, L):          # model string stored in the JSON
        return t_eb * (n - 0.5) + ts + (nj + n6p) * L * ts

    t_eb = np.linspace(1, 30, 300)
    fig, ax = plt.subplots(figsize=(W, 3.6))
    for (n, L), c in (((4, 101), C1), ((16, 101), C2), ((16, 397), C3)):
        ax.plot(t_eb, unsync(t_eb, n, L), color=c, lw=2.2, label=f"BBM (unsynchronized), N = {n}, L = {L}")
    mc_x, mc_y = [], []
    for key, v in a4["examples"].items():
        n = int(key.split(",")[0].split("=")[1])
        tt = float(key.split("T_EB=")[1].rstrip("s"))
        mc_x.append(tt)
        mc_y.append(v["scan_monte_carlo_s"] + ts + (nj + n6p) * a4["L"] * ts)
    ax.plot(mc_x, mc_y, "o", ms=6.5, mfc="white", mec=TEXT1, mew=1.4, ls="",
            label=f"Monte Carlo scan + join/6P terms (L = {a4['L']})")
    for L, ls in ((101, "-"), (397, "--")):
        worst, mean = L * ts, L * ts / 2
        ax.axhline(worst, color=TEXT1, ls=ls, lw=1.6,
                   label=f"Synchronized MBB, L = {L}: ≤ {worst:.2f} s (mean {mean:.2f} s)")
    ax.set_yscale("log")
    ax.set_xlim(0, 30.5)
    ax.set_ylim(0.6, 800)
    ax.set_xlabel("EB period $T_{EB}$ (s)")
    ax.set_ylabel("Expected handoff latency (s, log)")
    style(ax, grid_axis="both")
    ax.grid(which="minor", axis="y", color="#f1f1f1", lw=0.5)
    fig.legend(loc="outside lower center", ncol=2, columnspacing=1.2, handlelength=2.2)
    save(fig, "a4_handoff_latency.png")


# ----------------------------------------------------------------- topology
def fig_topology() -> None:
    col = {1: C1, 2: C2}
    fig, ax = plt.subplots(figsize=(W, 4.3))
    for a, b in topo.links():
        (xa, ya), (xb, yb) = topo.POSITIONS[a], topo.POSITIONS[b]
        cross = topo.home_net(a) != topo.home_net(b)
        ax.plot([xa, xb], [ya, yb], color=TEXT1 if cross else "#9a9a9a", ls="--" if cross else "-",
                lw=2.6 if cross else 1.4, zorder=1, dashes=(4, 2.5) if cross else (None, None))
    x4, y4 = topo.POSITIONS[4]
    ax.add_patch(plt.Circle((x4, y4), topo.TX_RANGE_M, fill=False, ls=(0, (2, 2)), lw=1.1, color=TEXT2))
    ax.add_patch(plt.Circle((x4, y4), topo.INT_RANGE_M, fill=False, ls=(0, (1, 3)), lw=1.1, color=TEXT2))
    for mid, (x, y) in topo.POSITIONS.items():
        net = topo.home_net(mid)
        root = mid in topo.ROOTS
        ax.scatter(x, y, s=620 if root else 380, marker="s" if root else "o", color=col[net],
                   edgecolor="white", linewidth=2.0, zorder=3)
        ax.text(x, y, f"R{net}" if root else str(mid), color="white", ha="center", va="center",
                fontsize=10.5, weight="bold", zorder=4)
        if root:
            ax.text(x, y - 13, f"id {mid}", ha="center", va="top", fontsize=9, color=TEXT1)
    ax.text(100, 4, "1–4", ha="center", va="bottom", fontsize=9.5, weight="bold", color=TEXT1)
    ax.annotate("node 4: handoff R2 → R1 at t = 450 s\n(subtree: node 2)", xy=(x4 + 4, y4 + 6), xytext=(55, 88),
                fontsize=9, ha="center", va="center", color=TEXT1,
                bbox=dict(facecolor="white", edgecolor="none", pad=1.5),
                arrowprops=dict(arrowstyle="->", lw=1.0, color=TEXT1, shrinkB=8))
    ax.text(x4 + 37, y4 + 37, "50 m", fontsize=9, color=TEXT2, ha="left", va="bottom")
    ax.text(x4 + 73, y4 + 73, "100 m", fontsize=9, color=TEXT2, ha="left", va="bottom")
    handles = [
        plt.Line2D([], [], marker="o", ls="", ms=9, color=C1, label="R1 network (PAN 0x5101, 1 pkt / 30 s)"),
        plt.Line2D([], [], marker="o", ls="", ms=9, color=C2, label="R2 network (PAN 0x5102, 1 pkt / 10 s)"),
        plt.Line2D([], [], color="#9a9a9a", lw=1.4, label=f"intra-network TX link (≤ {topo.TX_RANGE_M:g} m)"),
        plt.Line2D([], [], color=TEXT1, lw=2.6, ls="--", label="cross-network link 1–4"),
        plt.Line2D([], [], color=TEXT2, lw=1.1, ls=(0, (2, 2)), label="node 4 TX range (50 m)"),
        plt.Line2D([], [], color=TEXT2, lw=1.1, ls=(0, (1, 3)), label="node 4 interference range (100 m)"),
    ]
    fig.legend(handles=handles, loc="outside lower center", ncol=2, columnspacing=1.5, handlelength=2.4)
    ax.set_aspect("equal")
    ax.set_xlim(-22, 228)
    ax.set_ylim(-62, 102)
    ax.set_xticks(range(0, 201, 50))
    ax.set_yticks(range(-40, 81, 40))
    ax.set_xlabel("x (m)")
    ax.set_ylabel("y (m)")
    style(ax, grid_axis="both")
    save(fig, "baseline_topology.png")


# ----------------------------------------------------------------- simulation figures
SHORT = {"baseline": "BBM\n(baseline)", "sync_unpart": "MBB\nunpart.", "sync_part": "MBB\npart.",
         "dyn_rev": "Reverse\nMBB (B8)"}


def bars2(ax, groups, agg, keys, log, fmt):
    x = np.arange(len(groups))
    w = 0.38
    for i, (k, c) in enumerate(zip(keys, (C1, C2))):
        m = np.array([agg[g][k]["mean"] for g in groups])
        s = np.array([agg[g][k]["std"] for g in groups])
        xs = x + (i - 0.5) * w
        ax.bar(xs, np.maximum(m, 1e-9), w * 0.9, yerr=s, color=c, capsize=3.5,
               error_kw={"elinewidth": 1.1, "ecolor": TEXT1, "capthick": 1.1})
        for xi, mi, si in zip(xs, m, s):
            top = mi + si
            y = top * 1.25 if log else top + 0.35
            ax.text(xi, y, fmt(mi), ha="center", va="bottom", rotation=90, fontsize=9, color=TEXT1)
    ax.set_xticks(x, [SHORT[g] for g in groups])
    if log:
        ax.set_yscale("log")
    style(ax)


def fig_outage(agg: dict) -> None:
    a = {g: agg[g] for g in ("baseline", "sync_unpart", "sync_part")}
    a["dyn_rev"] = {k[4:]: v for k, v in agg["dynamic_reverse"].items() if k.startswith("rev_")}
    groups = ["baseline", "sync_unpart", "sync_part", "dyn_rev"]
    fig, axs = plt.subplots(1, 2, figsize=(W, 3.5))
    bars2(axs[0], groups, a, ["outage_node4_ms", "outage_node2_ms"], True,
          lambda v: f"{v / 1e3:.1f} s" if v >= 1e4 else f"{v:.0f} ms")
    axs[0].set_ylim(100, 1e6)
    axs[0].set_ylabel("Outage to first delivery (ms, log)")
    axs[0].set_title("(a) Handoff outage", loc="left")
    bars2(axs[1], groups, a, ["lost_node4", "lost_node2"], False, lambda v: f"{v:.2f}")
    axs[1].set_ylim(0, 12.5)
    axs[1].set_ylabel("Lost packets during handoff")
    axs[1].set_title("(b) Packet loss", loc="left")
    handles = [plt.Rectangle((0, 0), 1, 1, color=C1, label="Node 4 (handed-off border node)"),
               plt.Rectangle((0, 0), 1, 1, color=C2, label="Node 2 (subtree)")]
    fig.legend(handles=handles, loc="outside lower center", ncol=2)
    save(fig, "compare_handoff_outage.png")


def fig_sync(sl: dict) -> None:
    agg, per = sl["aggregate"], sl["per_seed"]
    fig, axs = plt.subplots(1, 2, figsize=(W, 3.3), width_ratios=[1.75, 1])
    ax = axs[0]
    env = A3_DRIFT_US_PER_S * A3_RESYNC_S
    ax.axhspan(0, env, color=C3, alpha=0.18, lw=0)
    ax.axhline(env, color=C3, lw=1.4)
    ax.text(0.15, env + 12, f"A3 envelope ≤ {env:g} µs", fontsize=9, va="bottom", color=TEXT1)
    ax.axhline(SYNC_ALARM_US, color=C2, ls="--", lw=1.4)
    ax.text(0.15, SYNC_ALARM_US + 12, f"SYNC_ALARM threshold {SYNC_ALARM_US:g} µs", fontsize=9,
            va="bottom", color=TEXT1)
    names = {"sync_unpart": "unpart.", "sync_part": "part.", "dynamic_reverse": "dyn. rev."}
    ticks, labels, x = [], [], 0
    for gi, g in enumerate(names):
        for seed, r in per[g].items():
            ax.plot(x, r["sync_diff_abs_max_us"], "o", ms=8, color=C1, zorder=3)
            ax.text(x, 70, f"n = {r['sync_samples']}", rotation=90, ha="center", va="bottom", fontsize=9,
                    color=TEXT2)
            ticks.append(x)
            labels.append(f"s{seed}")
            x += 1
        ax.text(x - 2, -0.13, names[g], transform=ax.get_xaxis_transform(), ha="center", va="top", fontsize=9.5,
                weight="bold")
        x += 0.6
    ax.set_xticks(ticks, labels)
    ax.set_xlim(-0.6, ticks[-1] + 0.6)
    ax.set_ylim(-30, 680)
    ax.set_ylabel("Max |R2 − R1 ASN-0 offset| (µs)")
    ax.set_title("(a) Per run, 4 s probes (n = probes)", loc="left")
    style(ax)

    ax = axs[1]
    b = agg["baseline"]["root_start_offset_ms"]
    vals = [b["mean"]] + [agg[g]["sync_diff_abs_max_us"]["mean"] / 1e3 for g in ("sync_unpart", "sync_part")]
    errs = [b["std"]] + [agg[g]["sync_diff_abs_max_us"]["std"] / 1e3 for g in ("sync_unpart", "sync_part")]
    ax.bar(range(3), vals, 0.6, yerr=errs, color=C1, capsize=4,
           error_kw={"elinewidth": 1.1, "ecolor": TEXT1, "capthick": 1.1})
    ax.text(0, vals[0] + errs[0] + 80, f"{vals[0]:.0f} ±\n{errs[0]:.0f} ms", ha="center", va="bottom", fontsize=9)
    for i in (1, 2):
        ax.text(i, 80, "0 µs\n(all runs)", ha="center", va="bottom", fontsize=9)
    ax.set_xticks(range(3), ["BBM\nstart", "MBB\nunpart.", "MBB\npart."])
    ax.set_ylim(0, 4600)
    ax.set_ylabel("Inter-root offset (ms)")
    ax.set_title("(b) Offset magnitude", loc="left")
    style(ax)
    save(fig, "sync_diff_over_time.png")


def fig_interference(agg: dict) -> None:
    groups = ["baseline", "sync_unpart", "sync_part"]
    fig, axs = plt.subplots(1, 3, figsize=(W, 2.95))
    spec = ((axs[0], "pdr_pct", "PDR (%)", "(a) PDR", (97.5, 100.45), "{:.2f}"),
            (axs[1], "latency_ms", "Mean latency (ms)", "(b) Mean latency", None, "{:.0f}"),
            (axs[2], "latency_p95_ms", "95th-pct. latency (ms)", "(c) Tail latency", None, "{:.0f}"))
    for ax, key, ylab, title, lim, f in spec:
        m = [agg[g][key]["mean"] for g in groups]
        s = [agg[g][key]["std"] for g in groups]
        ax.bar(range(3), m, 0.62, yerr=s, color=[C1, C2, C3], capsize=4,
               error_kw={"elinewidth": 1.1, "ecolor": TEXT1, "capthick": 1.1})
        top = lim[1] if lim else max(mi + si for mi, si in zip(m, s)) * 1.2
        for i, (mi, si) in enumerate(zip(m, s)):
            ax.text(i, mi + si + 0.015 * (top - (lim[0] if lim else 0)), f.format(mi), ha="center",
                    va="bottom", fontsize=9)
        ax.set_ylim(*(lim if lim else (0, top)))
        ax.set_xticks(range(3), ["BBM", "MBB\nunpart.", "MBB\npart."])
        ax.set_ylabel(ylab)
        ax.set_title(title, loc="left")
        style(ax)
    save(fig, "interference_pdr.png")


def fig_dynamic(sl: dict) -> None:
    agg = sl["aggregate"]["dynamic_reverse"]
    per = sl["per_seed"]["dynamic_reverse"]
    ho = np.array([[h["time_s"] for h in r["handoffs"]] for r in per.values()]).mean(0)
    rev_t = ho[1]

    fig, axs = plt.subplots(2, 1, figsize=(W, 4.4), sharex=True)
    ax = axs[0]
    wins = (("pre", PRE_WINDOW_S), ("post", DYN_POST1_S), ("post_reverse", DYN_POST2_S))
    for root, c in ((1, C1), (2, C2)):
        for wi, (name, (t0, t1)) in enumerate(wins):
            v = agg[f"load_R{root}_{name}"]
            ax.fill_between([t0, t1], v["mean"] - v["std"], v["mean"] + v["std"], color=c, alpha=0.2, lw=0)
            ax.plot([t0, t1], [v["mean"]] * 2, color=c, lw=3.0, solid_capstyle="butt",
                    label=f"R{root} delivered load" if wi == 0 else None)
            dy = 0.045 if (root == 1) == (name != "post") else -0.045
            if name == "post" and root == 2:
                dy = -0.05
            if name == "post" and root == 1:
                dy = 0.04
            ax.text((t0 + t1) / 2, v["mean"] + dy, f"{v['mean']:.2f}", ha="center",
                    va="bottom" if dy > 0 else "top", fontsize=9, color=TEXT1)
    ax.axvspan(REVERSE_S, rev_t, color="#efefef", lw=0)
    ax.set_ylim(0, 0.95)
    ax.set_ylabel("Load (pkt/s)")
    ax.legend(loc="upper left", ncol=2, frameon=True, facecolor="white", edgecolor="none", framealpha=1)
    style(ax)

    ax = axs[1]
    jw = (("jain_pre", PRE_WINDOW_S), ("jain_post", DYN_POST1_S),
          ("jain_after_rate_change", (REVERSE_S, rev_t)), ("jain_post_reverse", DYN_POST2_S))
    for i, (k, (t0, t1)) in enumerate(jw):
        v = agg[k]
        ax.plot([t0, t1], [v["mean"]] * 2, color=C1, lw=3.0, solid_capstyle="butt",
                label="Jain index of delivered load (window)" if i == 0 else None)
        if k == "jain_after_rate_change":
            ax.text(t1 + 8, v["mean"], f"{v['mean']:.3f}", ha="left", va="center", fontsize=9)
        else:
            ax.text((t0 + t1) / 2, v["mean"] + 0.02, f"{v['mean']:.3f}", ha="center", va="bottom", fontsize=9)
    dx = [int(d["t_ms"]) / 1e3 for r in per.values() for d in r["decisions"]]
    dj = [float(d["j"]) for r in per.values() for d in r["decisions"]]
    ax.plot(dx, dj, "D", ms=6, color=C2, mec="white", mew=0.8, ls="",
            label="controller decision (60 s window, 3 seeds)")
    ax.axhline(0.9, color=TEXT2, ls="--", lw=1.2)
    ax.text(1495, 0.91, "decision threshold J = 0.9", ha="right", va="bottom", fontsize=9, color=TEXT2)
    ax.axvspan(REVERSE_S, rev_t, color="#efefef", lw=0)
    ax.set_ylim(0.5, 1.1)
    ax.set_ylabel("Jain index J")
    ax.set_xlabel("Simulation time (s)")
    ax.set_xlim(250, 1500)
    ax.legend(loc="lower right", ncol=1, frameon=True, facecolor="white", edgecolor="none", framealpha=1)
    style(ax)

    marks = [(ho[0], f"MBB R2→R1\n{ho[0]:.0f} s", "center"), (REVERSE_S, f"rates swapped\n{REVERSE_S:.0f} s", "right"),
             (rev_t, f"MBB R1→R2\n{rev_t:.0f} s", "left")]
    for a in axs:
        for t, *_ in marks:
            a.axvline(t, color=TEXT1, lw=1.0, ls=":")
    for t, lab, ha in marks:
        axs[0].text(t + {"left": 4, "right": -4, "center": 0}[ha], 1.02, lab, ha=ha, va="bottom", fontsize=9,
                    color=TEXT1, transform=axs[0].get_xaxis_transform())
    save(fig, "dynamic_reverse_timeline.png")


def main() -> int:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    an = load("analytical_results.json")
    sl = load("sync_lb_results.json")
    fig_a1(an)
    fig_a2(an)
    fig_a3(an)
    fig_a4(an)
    fig_topology()
    fig_outage(sl["aggregate"])
    fig_sync(sl)
    fig_interference(sl["aggregate"])
    fig_dynamic(sl)
    return 0


if __name__ == "__main__":
    sys.exit(main())
