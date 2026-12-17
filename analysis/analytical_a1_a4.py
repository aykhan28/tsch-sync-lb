#!/usr/bin/env python3
"""Analytical part A1-A4 for tsch-sync-lb (Assignment 2).

A1: ASK/OOK, FSK, BPSK waveforms; IEEE 802.15.4 2.4 GHz O-QPSK DSSS chip
    sequences; processing gain.
A2: TSCH 10 ms timeslot timing diagram and max-frame/ACK fit check.
A3: Two-network synchronization budget under +/-30 ppm drift.
A4: Unsynchronized vs synchronized (make-before-break) handoff latency.

Usage:  ./.venv/bin/python analysis/analytical_a1_a4.py
Output: docs/figures/*.png and docs/analytical_results.json
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIG_DIR = ROOT / "docs" / "figures"
RESULTS_PATH = ROOT / "docs" / "analytical_results.json"
CONTIKI = ROOT / "third_party" / "contiki-ng"
COOJA_BER_RADIO = (
    CONTIKI / "tools" / "cooja" / "java" / "org" / "contikios" / "cooja"
    / "mspmote" / "interfaces" / "Msp802154BitErrorRadio.java"
)
DPI = 300
RNG_SEED = 1

# ---------------------------------------------------------------------------
# A1 - Modulation and DSSS
# ---------------------------------------------------------------------------
BITS = "0101"

# IEEE 802.15.4-2020 Table 12-1 (2450 MHz O-QPSK), chips c0..c31 of symbol 0.
CHIP_SYMBOL_0 = "11011001110000110101001000101110"


def chip_table() -> list[str]:
    """Build the 16-entry symbol-to-chip table from the standard's structure.

    Symbols 1..7 are cyclic right shifts of symbol 0 by 4*k chips; symbols
    8..15 equal symbols 0..7 with every odd-indexed chip (c1, c3, ...) inverted.
    """
    table = []
    for k in range(8):
        shift = 4 * k
        table.append(CHIP_SYMBOL_0[-shift:] + CHIP_SYMBOL_0[:-shift] if shift else CHIP_SYMBOL_0)
    for k in range(8):
        table.append("".join(c if i % 2 == 0 else str(1 - int(c)) for i, c in enumerate(table[k])))
    return table


def oqpsk_to_msk(chips: str) -> str:
    """Equivalent 31-chip MSK representation: m_i = c_i XOR c_{i+1} XOR [i even]."""
    c = [int(x) for x in chips]
    return "".join(str(c[i] ^ c[i + 1] ^ ((i + 1) % 2)) for i in range(31))


def read_cooja_msk_table() -> list[int] | None:
    """Parse mskEncodeTable from the local Cooja clone, if present."""
    if not COOJA_BER_RADIO.exists():
        return None
    text = COOJA_BER_RADIO.read_text()
    start = text.find("mskEncodeTable = {")
    if start < 0:
        return None
    body = text[start:text.find("};", start)]
    values = [int(tok) for tok in body.split("{", 1)[1].replace("\n", " ").split(",") if tok.strip()]
    return values if len(values) == 16 else None


def a1(results: dict) -> None:
    table = chip_table()

    # Bit-to-symbol mapping. 802.15.4 maps b0..b3 of each 4-bit group to the
    # symbol value b0 + 2*b1 + 4*b2 + 8*b3, and b0 is transmitted first (LSB-first).
    msb_first_value = int(BITS, 2)            # "0101" read MSB-first -> 5
    lsb_first_value = int(BITS[::-1], 2)      # "0101" as b0 b1 b2 b3 -> 10

    cooja = read_cooja_msk_table()
    cooja_check = None
    if cooja is not None:
        matches = sum(oqpsk_to_msk(table[k]) == format(cooja[k], "032b")[1:] for k in range(16))
        cooja_check = {"source": str(COOJA_BER_RADIO.relative_to(ROOT)), "symbols_matching": matches}

    chip_rate = 2.0e6
    bit_rate = 250e3
    pg_linear = chip_rate / bit_rate
    results["A1"] = {
        "bits": BITS,
        "symbol_value_msb_first": msb_first_value,
        "symbol_value_lsb_first_802154": lsb_first_value,
        "chips_symbol_5": table[5],
        "chips_symbol_10": table[10],
        "chips_symbol_0": table[0],
        "cooja_msk_table_check": cooja_check,
        "chip_rate_mcps": chip_rate / 1e6,
        "bit_rate_kbps": bit_rate / 1e3,
        "symbol_rate_ksps": 62.5,
        "chips_per_symbol": 32,
        "bits_per_symbol": 4,
        "processing_gain_linear": pg_linear,
        "processing_gain_db": 10 * math.log10(pg_linear),
    }

    # --- Figure: ASK/OOK, FSK, BPSK for "0101" ---
    tb = 1.0                      # normalized bit duration
    fs = 2000                     # samples per bit
    fc = 4.0                      # carrier cycles per bit (ASK/BPSK)
    f0, f1 = 2.0, 4.0             # FSK tones (cycles per bit) for bit 0 / bit 1
    bits = np.array([int(b) for b in BITS])
    t = np.arange(len(bits) * fs) / fs * tb
    b_t = np.repeat(bits, fs)
    ask = b_t * np.sin(2 * np.pi * fc * t)
    fsk = np.sin(2 * np.pi * np.where(b_t == 1, f1, f0) * t)
    bpsk = np.sin(2 * np.pi * fc * t + np.pi * (1 - b_t))   # bit 1 -> 0 rad, bit 0 -> pi rad

    fig, axes = plt.subplots(4, 1, figsize=(10, 8), sharex=True)
    panels = [
        (b_t, "Data bits", "Level"),
        (ask, "ASK / OOK (carrier on for 1, off for 0)", "Amplitude"),
        (fsk, f"FSK (f0 = {f0:g}/Tb for 0, f1 = {f1:g}/Tb for 1)", "Amplitude"),
        (bpsk, "BPSK (phase 0 for 1, phase π for 0)", "Amplitude"),
    ]
    for ax, (sig, title, ylabel) in zip(axes, panels):
        ax.plot(t, sig, lw=1.2, color="#1f4e79")
        ax.set_title(title, fontsize=10, loc="left")
        ax.set_ylabel(ylabel)
        ax.set_ylim(-1.3, 1.3)
        for k in range(len(bits) + 1):
            ax.axvline(k * tb, color="grey", ls="--", lw=0.8)
        ax.grid(alpha=0.3)
    for k, b in enumerate(bits):
        axes[0].text((k + 0.5) * tb, 1.1, str(b), ha="center", fontsize=11, weight="bold")
    axes[-1].set_xlabel("Time (bit periods Tb)")
    fig.suptitle('A1 - Bit sequence "0101": ASK/OOK, FSK and BPSK', weight="bold")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "a1_modulation_0101.png", dpi=DPI)
    plt.close(fig)

    # --- Figure: 32-chip sequences (both mapping conventions) ---
    fig, axes = plt.subplots(2, 1, figsize=(11, 4.5), sharex=True)
    for ax, sym, label in [
        (axes[0], 10, "Symbol 10 (802.15.4 LSB-first: b0..b3 = 0,1,0,1)"),
        (axes[1], 5, "Symbol 5 (MSB-first reading of 0101)"),
    ]:
        chips = np.array([int(c) for c in table[sym]])
        ax.step(np.arange(33), np.append(chips, chips[-1]), where="post", color="#7a1f1f")
        ax.set_yticks([0, 1])
        ax.set_ylim(-0.3, 1.5)
        ax.set_title(f"{label}: {table[sym]}", fontsize=9, loc="left", family="monospace")
        for k in range(0, 33, 4):
            ax.axvline(k, color="grey", ls=":", lw=0.7)
        ax.grid(alpha=0.2)
    axes[-1].set_xlabel("Chip index c0..c31 (Tc = 0.5 µs)")
    fig.suptitle("A1 - IEEE 802.15.4 2.4 GHz O-QPSK 32-chip PN sequences", weight="bold")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "a1_chip_sequences.png", dpi=DPI)
    plt.close(fig)


# ---------------------------------------------------------------------------
# A2 - TSCH timeslot
# ---------------------------------------------------------------------------
# Values cross-checked against third_party/contiki-ng/os/net/mac/tsch/
# tsch-timeslot-timing.c (tsch_timeslot_timing_us_10000) and tsch-conf.h.
TS = {
    "CCAOffset": 1800, "CCA": 128, "TxOffset": 2120, "RxWait": 2200,
    "RxAckDelay": 800, "TxAckDelay": 1000, "AckWait": 400,
    "MaxAck": 2400, "MaxTx": 4256, "TimeslotLength": 10000,
}
US_PER_BYTE = 32          # 250 kbps -> 8 bits * 4 us
SHR_PHR_BYTES = 4 + 1 + 1  # preamble (4) + SFD (1) + PHR (1)
IMM_ACK_PSDU = 5           # FCF(2) + Seq(1) + FCS(2)
EACK_PSDU = 17             # assumed Enh-ACK: FCF 2 + Seq 1 + dst addr 8 + time-correction IE 4 + FCS 2


def frame_us(psdu_bytes: int) -> int:
    return (psdu_bytes + SHR_PHR_BYTES) * US_PER_BYTE


def a2(results: dict) -> None:
    rx_offset = TS["TxOffset"] - TS["RxWait"] // 2           # Contiki centers RxWait on TxOffset
    tx_frame = frame_us(127)
    tx_end = TS["TxOffset"] + tx_frame
    ack_start = tx_end + TS["TxAckDelay"]
    ack_listen = (tx_end + TS["RxAckDelay"], tx_end + TS["RxAckDelay"] + TS["AckWait"])
    acks = {"imm_ack_5B": frame_us(IMM_ACK_PSDU), "enh_ack_17B": frame_us(EACK_PSDU), "max_ack_bound": TS["MaxAck"]}
    ends = {k: ack_start + v for k, v in acks.items()}
    margins = {k: TS["TimeslotLength"] - v for k, v in ends.items()}
    # Worst case: a frame that starts at the very end of the RX guard window.
    late_tx_end = TS["TxOffset"] + TS["RxWait"] // 2 + tx_frame
    late_eack_end = late_tx_end + TS["TxAckDelay"] + acks["enh_ack_17B"]

    results["A2"] = {
        "timing_us": TS | {"RxOffset": rx_offset},
        "max_frame_psdu_bytes": 127,
        "max_frame_airtime_us": tx_frame,
        "max_frame_matches_contiki_MaxTx": tx_frame == TS["MaxTx"],
        "tx_end_us": tx_end,
        "ack_start_us": ack_start,
        "ack_listen_window_us": ack_listen,
        "ack_airtime_us": acks,
        "slot_end_after_ack_us": ends,
        "remaining_margin_us": margins,
        "late_by_guard_eack_end_us": late_eack_end,
        "late_by_guard_margin_us": TS["TimeslotLength"] - late_eack_end,
    }

    fig, ax = plt.subplots(figsize=(12, 5.0))
    rows = {"Transmitter": 2.0, "Receiver": 1.0, "Receiver guard": 0.0}
    h = 0.35

    def bar(row, start, length, color, label, hatch=None, above=False):
        ax.broken_barh([(start, length)], (rows[row] - h / 2, h), facecolors=color,
                       edgecolor="black", lw=0.6, hatch=hatch)
        y = rows[row] + h / 2 + 0.12 if above else rows[row]
        ax.text(start + length / 2, y, label, ha="center", va="center", fontsize=7.5)

    bar("Transmitter", TS["CCAOffset"], TS["CCA"], "#f2c14e", "CCA", above=True)
    bar("Transmitter", TS["TxOffset"], tx_frame, "#4f81bd", f"TX 127 B PSDU + SHR/PHR\n{tx_frame} µs")
    bar("Transmitter", ack_listen[0], TS["AckWait"], "#c0504d", "AckWait 400 µs", above=True)
    bar("Receiver guard", rx_offset, TS["RxWait"], "#9bbb59", "")
    ax.text(rx_offset + TS["RxWait"] + 80, 0.0, f"TsRxWait 2200 µs = ±1100 µs around TxOffset (RxOffset = {rx_offset} µs)", va="center", fontsize=7.5)
    bar("Receiver", TS["TxOffset"], tx_frame, "#b7cde8", "RX frame")
    bar("Receiver", ack_start, acks["enh_ack_17B"], "#8064a2", f"Enh-ACK\n{acks['enh_ack_17B']} µs")
    ax.broken_barh([(ack_start, TS["MaxAck"])], (rows["Receiver"] - h / 2 - 0.08, 0.05), facecolors="#8064a2", alpha=0.4)
    ax.text(ack_start + TS["MaxAck"] / 2, 0.62, f"MaxAck bound {TS['MaxAck']} µs → ends {ends['max_ack_bound']} µs",
            ha="center", fontsize=7)

    def dim(x0, x1, y, text):
        ax.annotate("", xy=(x0, y), xytext=(x1, y), arrowprops=dict(arrowstyle="<->", lw=0.8))
        ax.text((x0 + x1) / 2, y + 0.05, text, ha="center", fontsize=7.5)

    dim(0, TS["TxOffset"], 2.45, "TsTxOffset 2120 µs")
    dim(tx_end, ack_start, 2.45, "TsTxAckDelay 1000 µs")
    dim(ends["enh_ack_17B"], TS["TimeslotLength"], 1.38, f"margin {margins['enh_ack_17B']} µs")
    for x in (0, TS["TimeslotLength"]):
        ax.axvline(x, color="black", lw=1.5)
    ax.axvline(TS["TxOffset"], color="grey", ls="--", lw=0.8)
    ax.set_xlim(-200, 10300)
    ax.set_ylim(-0.5, 2.75)
    ax.set_yticks(list(rows.values()), list(rows.keys()))
    ax.set_xlabel("Time within timeslot (µs)")
    ax.set_title("A2 - TSCH 10 ms timeslot (Contiki-NG tsch_timeslot_timing_us_10000)", weight="bold")
    ax.grid(axis="x", alpha=0.3)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "a2_timeslot.png", dpi=DPI)
    plt.close(fig)


# ---------------------------------------------------------------------------
# A3 - Synchronization of two networks
# ---------------------------------------------------------------------------
def a3(results: dict) -> None:
    ppm_each = 30.0
    rel_drift_us_per_s = 2 * ppm_each           # 60 ppm -> 60 us/s
    guard_total = TS["RxWait"]                   # 2200 us
    one_sided = guard_total / 2                  # 1100 us
    half_one_sided = one_sided / 2               # 550 us
    t_one_sided = one_sided / rel_drift_us_per_s
    t_half = half_one_sided / rel_drift_us_per_s
    safety = 2.0
    resync_period = math.floor(t_half / safety)  # integer seconds
    results["A3"] = {
        "relative_drift_us_per_s": rel_drift_us_per_s,
        "def1_threshold_us_TsRxWait_over_2": one_sided,
        "def1_max_time_s": t_one_sided,
        "def2_threshold_us_half_of_one_sided": half_one_sided,
        "def2_max_time_s": t_half,
        "safety_factor": safety,
        "recommended_resync_period_s": resync_period,
        "offset_at_resync_us": resync_period * rel_drift_us_per_s,
    }

    t = np.linspace(0, 25, 500)
    fig, ax = plt.subplots(figsize=(8, 4.5))
    ax.plot(t, rel_drift_us_per_s * t, color="#1f4e79", label="Worst-case offset (60 ppm)")
    ax.axhline(one_sided, color="#c0504d", ls="--", label=f"TsRxWait/2 = {one_sided:.0f} µs → {t_one_sided:.2f} s")
    ax.axhline(half_one_sided, color="#e46c0a", ls="--", label=f"Half of one-sided guard = {half_one_sided:.0f} µs → {t_half:.2f} s")
    ax.axvline(resync_period, color="#4f6228", ls=":", label=f"Recommended re-sync period = {resync_period} s")
    saw = rel_drift_us_per_s * np.mod(t, resync_period)
    ax.plot(t, saw, color="#4f6228", lw=1, alpha=0.7, label="Offset with periodic controller re-sync")
    ax.set_xlabel("Time since last synchronization (s)")
    ax.set_ylabel("Inter-network clock offset (µs)")
    ax.set_ylim(0, 1500)
    ax.set_title("A3 - Two-root drift budget (±30 ppm each)", weight="bold")
    ax.legend(fontsize=8, loc="upper left")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "a3_sync_drift.png", dpi=DPI)
    plt.close(fig)


# ---------------------------------------------------------------------------
# A4 - Handoff time
# ---------------------------------------------------------------------------
SLOT_S = 0.010
N_JOIN = 3      # DIS -> DIO -> DAO exchanges in shared cells
N_6P = 2        # 6P request + response


def handoff_unsync(t_eb, n_ch, length):
    """E[T] = T_EB (N - 1/2) + T_slot + (N_JOIN + N_6P) * L * T_slot."""
    scan = t_eb * (n_ch - 0.5)
    return scan + SLOT_S + (N_JOIN + N_6P) * length * SLOT_S


def handoff_sync_mbb(length):
    """Pre-reserved cells: expected L*Ts/2, worst case one slotframe L*Ts."""
    return length * SLOT_S / 2, length * SLOT_S


def mc_scan(t_eb, n_ch, trials, rng):
    """Monte Carlo of the scan phase: each EB lands on a uniform random channel."""
    phase = rng.uniform(0, t_eb, trials)
    k = rng.geometric(1.0 / n_ch, trials)        # EB index that hits the scan channel
    return phase + (k - 1) * t_eb


def a4(results: dict) -> None:
    rng = np.random.default_rng(RNG_SEED)
    length = 101
    examples = {}
    for n_ch in (4, 16):
        for t_eb in (1, 4, 16, 30):
            mc = mc_scan(t_eb, n_ch, 200_000, rng).mean()
            examples[f"N={n_ch},T_EB={t_eb}s"] = {
                "unsync_expected_s": handoff_unsync(t_eb, n_ch, length),
                "scan_closed_form_s": t_eb * (n_ch - 0.5),
                "scan_monte_carlo_s": float(mc),
            }
    mean_mbb, worst_mbb = handoff_sync_mbb(length)
    results["A4"] = {
        "model": "E[T_unsync] = T_EB*(N-1/2) + T_slot + (N_JOIN+N_6P)*L*T_slot",
        "N_JOIN": N_JOIN, "N_6P": N_6P, "L": length, "T_slot_s": SLOT_S,
        "examples": examples,
        "sync_mbb_expected_s": mean_mbb,
        "sync_mbb_worst_s": worst_mbb,
    }

    t_eb = np.linspace(1, 30, 300)
    fig, ax = plt.subplots(figsize=(8, 4.8))
    styles = {(4, 101): "#4f81bd", (16, 101): "#c0504d", (16, 397): "#8064a2"}
    for (n_ch, L), color in styles.items():
        ax.plot(t_eb, handoff_unsync(t_eb, n_ch, L), color=color, label=f"Unsynchronized, N={n_ch}, L={L}")
    for L, ls in ((101, "-"), (397, "--")):
        mean_s, worst_s = handoff_sync_mbb(L)
        ax.axhline(worst_s, color="#4f6228", ls=ls, label=f"Synchronized MBB, L={L}: ≤ {worst_s:.2f} s (mean {mean_s:.2f} s)")
    ax.set_yscale("log")
    ax.set_xlabel("EB period T_EB (s)")
    ax.set_ylabel("Expected handoff latency (s, log scale)")
    ax.set_title("A4 - Handoff latency: unsynchronized vs pre-reserved MBB (Ts = 10 ms)", weight="bold")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.3, which="both")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "a4_handoff_latency.png", dpi=DPI)
    plt.close(fig)


def main() -> None:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    results: dict = {}
    a1(results)
    a2(results)
    a3(results)
    a4(results)
    RESULTS_PATH.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps({
        "A1": {k: results["A1"][k] for k in ("symbol_value_lsb_first_802154", "chips_symbol_10", "chips_symbol_5",
                                              "cooja_msk_table_check", "processing_gain_db")},
        "A2": {k: results["A2"][k] for k in ("max_frame_airtime_us", "max_frame_matches_contiki_MaxTx",
                                              "slot_end_after_ack_us", "remaining_margin_us", "late_by_guard_margin_us")},
        "A3": results["A3"],
        "A4": {"N=4,T_EB=16s": results["A4"]["examples"]["N=4,T_EB=16s"],
               "N=16,T_EB=16s": results["A4"]["examples"]["N=16,T_EB=16s"],
               "N=16,T_EB=1s": results["A4"]["examples"]["N=16,T_EB=1s"],
               "sync_mbb_worst_s": results["A4"]["sync_mbb_worst_s"]},
    }, indent=1))


if __name__ == "__main__":
    main()
