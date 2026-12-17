# Analytical Part (Assignment 2, A1–A4)

All numbers are produced by `analysis/analytical_a1_a4.py` (run with `./.venv/bin/python analysis/analytical_a1_a4.py`). Machine-readable results: `docs/analytical_results.json`. Figures: `docs/figures/` (300 dpi PNG).

---

## A1 — Modulation and DSSS

### A1.1 Time-domain waveforms for `0101`

![A1 modulation](figures/a1_modulation_0101.png)

Bit period $T_b$, carrier $f_c = 4/T_b$:

| Scheme | Bit 0 | Bit 1 |
|--------|-------|-------|
| ASK/OOK | $s(t)=0$ | $s(t)=A\sin(2\pi f_c t)$ |
| FSK | $A\sin(2\pi f_0 t)$, $f_0 = 2/T_b$ | $A\sin(2\pi f_1 t)$, $f_1 = 4/T_b$ |
| BPSK | $A\sin(2\pi f_c t + \pi)$ | $A\sin(2\pi f_c t)$ |

### A1.2 IEEE 802.15.4 (2.4 GHz O-QPSK) 32-chip sequence

**Bit-to-symbol mapping.** The PHY groups each octet into two 4-bit symbols. Within a symbol, bits $b_0 b_1 b_2 b_3$ are transmitted in that order and the symbol value is $b_0 + 2b_1 + 4b_2 + 8b_3$ (LSB first).

| Convention | Reading of `0101` | Symbol |
|------------|-------------------|--------|
| **802.15.4 (LSB-first, normative)**: $b_0b_1b_2b_3 = 0,1,0,1$ | $0 + 2 + 0 + 8$ | **10** |
| MSB-first reading of the string | $0\cdot8 + 1\cdot4 + 0\cdot2 + 1$ | 5 |

Chip sequences $c_0 \dots c_{31}$ (IEEE 802.15.4-2020 Table 12-1):

| Symbol | Chips $c_0 \dots c_{31}$ |
|--------|--------------------------|
| 0 (reference) | `11011001110000110101001000101110` |
| **10** (LSB-first `0101`) | `01111011100011001001011000000111` |
| 5 (MSB-first `0101`) | `00110101001000101110110110011100` |

![A1 chips](figures/a1_chip_sequences.png)

**Verification.** The script builds the table from the standard's structure: symbols 1–7 are cyclic right shifts of symbol 0 by $4k$ chips, and symbols 8–15 are symbols 0–7 with every odd-indexed chip inverted. Contiki-NG has no O-QPSK chip constants because the radio does the spreading in hardware. The Cooja clone, however, contains an independent 16-entry table in the equivalent 31-chip MSK representation (`mskEncodeTable` in `tools/cooja/java/org/contikios/cooja/mspmote/interfaces/Msp802154BitErrorRadio.java`). The O-QPSK→MSK transform
$$m_i = c_i \oplus c_{i+1} \oplus [\,i \text{ even}\,], \quad i = 0 \dots 30$$
reproduces **all 16/16** Cooja entries (MSB-aligned bits 30…0), which confirms the generated table, including symbols 5 and 10.

### A1.3 Processing gain

$$G_p = \frac{R_c}{R_b} = \frac{2\ \text{Mchip/s}}{250\ \text{kbit/s}} = 8 \;\Rightarrow\; 10\log_{10} 8 = \mathbf{9.03\ dB}$$

Equivalently, $32\ \text{chips/symbol} \,/\, 4\ \text{bits/symbol} = 8$ chips per bit (symbol rate 62.5 ksym/s).

### A1.4 DSSS and TSCH channel hopping are complementary

- **DSSS (within one channel)** spreads each symbol over a ~2 MHz bandwidth. After despreading, narrowband interference is suppressed by roughly $G_p \approx 9$ dB. The correlator also tolerates several chip errors, because the 16 sequences are separated by a large Hamming distance. The gain is modest, though. It cannot overcome a strong in-band interferer such as an overlapping 20 MHz Wi-Fi channel, or a deep frequency-selective fade that covers the whole 2 MHz channel.
- **TSCH channel hopping (across channels)** changes the physical channel in every timeslot ($ch = \text{HS}[(ASN + ch_{off}) \bmod N]$). Persistent interference and multipath fades are frequency-specific. Hopping therefore turns a permanently bad link into occasional slot losses, which link-layer retransmissions on a different frequency recover. Hopping does not help within a single slot.
- **Combined:** DSSS handles short-lived, partial-band impairments inside a slot. Hopping handles strong or long-lived narrowband interference and frequency-selective multipath across slots. Together they provide frequency diversity at two time scales.

---

## A2 — TSCH Timeslot and Guard Time

Values cross-checked against `third_party/contiki-ng/os/net/mac/tsch/tsch-timeslot-timing.c` (`tsch_timeslot_timing_us_10000`) and `tsch-conf.h` (`TSCH_CONF_RX_WAIT = 2200`):

| Parameter | µs | Note |
|-----------|----|------|
| TimeslotLength | 10000 | |
| CCAOffset / CCA | 1800 / 128 | |
| TsTxOffset | 2120 | |
| TsRxWait (guard) | 2200 | ±1100 µs |
| TsRxOffset | 1020 | Contiki-NG centers RxWait on TxOffset: $2120 - 2200/2$. The 802.15.4 default is 1120 (non-centered). |
| TsRxAckDelay / TsAckWait | 800 / 400 | ACK listen window [7176, 7576] µs |
| TsTxAckDelay | 1000 | |
| MaxTx / MaxAck | 4256 / 2400 | |

![A2 timeslot](figures/a2_timeslot.png)

**Max frame airtime.** At 250 kbps a byte takes $8 \times 4 = 32$ µs. PHY overhead = preamble 4 B + SFD 1 B + PHR 1 B = 6 B.
$$T_{frame} = (127 + 6) \times 32 = \mathbf{4256\ µs} \quad (= \texttt{MaxTx} \text{ in Contiki-NG})$$

**Slot budget (nominal TX start at TsTxOffset):**

| Event | Time (µs) |
|-------|-----------|
| TX start | 2120 |
| TX end | 2120 + 4256 = 6376 |
| ACK start | 6376 + 1000 = 7376 |

| ACK variant | PSDU | Airtime | ACK end | Remaining margin |
|-------------|------|---------|---------|------------------|
| Imm-ACK | 5 B | 352 µs | 7728 | **2272 µs** |
| Enh-ACK (assumed: FCF 2 + Seq 1 + dst 8 + time-correction IE 4 + FCS 2) | 17 B | 736 µs | 8112 | **1888 µs** |
| Upper bound `MaxAck` | — | 2400 µs | 9776 | **224 µs** |

**Worst case with clock offset.** Take a sender that is late by the full one-sided guard (+1100 µs). Its frame ends at 7476 µs, and the Enh-ACK ends at 9212 µs, still leaving 788 µs. A maximum-length frame plus its ACK therefore fits inside the 10 ms timeslot in every case considered.

---

## A3 — Synchronization of Two Networks

Each root drifts by up to ±30 ppm. In the worst case the two roots drift in opposite directions, so the relative drift is $60$ ppm $= 60$ µs/s. The offset after free-running time $t$ is $\Delta(t) = 60\,t$ µs.

"Half of the guard time" can be read in two ways, so both are computed:

| Definition | Threshold | $t_{max} = \text{threshold}/60$ |
|------------|-----------|--------------------------------|
| D1: $TsRxWait/2$ (one-sided guard, the point where a frame falls outside RxWait) | 1100 µs | **18.33 s** |
| D2: half of the one-sided guard, $TsRxWait/4$ (design target leaving 50 % margin) | 550 µs | **9.17 s** |

![A3 drift](figures/a3_sync_drift.png)

**Recommended controller re-sync period: 4 s.** This applies a safety factor of 2 to the stricter D2 bound. The worst-case offset at re-sync is 240 µs, which is 22 % of the one-sided guard. The remaining headroom absorbs re-sync message latency/jitter, temperature-induced drift above the 30 ppm nominal, and the intra-network TSCH keep-alive error that adds on top of the inter-root offset.

**Real-hardware synchronization methods for multiple roots:**
- **Common wired backbone with PTP (IEEE 1588)**: sub-µs accuracy with hardware timestamping. NTP over the backbone gives ~0.1–1 ms, which is enough only for loose coordination and marginal against a 1100 µs guard.
- **GPS/GNSS 1PPS** on each root: ~±100 ns to absolute time. ASN 0 is aligned to a shared epoch. Requires sky view.
- **Leader–follower reference**: one root is the time master. The others follow either over a dedicated serial/GPIO sync line (pulse plus ASN message) or by listening to the master's EBs over radio, i.e. one root joins the other as a TSCH child.
- **SDN controller-driven** (this project): the controller periodically distributes a reference (ASN plus timestamp) over the backbone and the roots correct their offset and drift (adaptive time sync).

---

## A4 — Handoff Time Estimation

### Unsynchronized (break-before-make) handoff

A node that leaves its network and joins another one goes through four phases:

1. **Scanning.** The node listens on one channel while EBs are sent every $T_{EB}$, each on an effectively uniform channel among $N$ (EB slot channel $= \text{HS}[(ASN + ch_{off}) \bmod N]$). The first EB arrives after a uniform phase in $[0, T_{EB}]$, and the index of the first EB on the scan channel is geometric with $p = 1/N$:
$$E[T_{scan}] = \frac{T_{EB}}{2} + (N-1)\,T_{EB} = T_{EB}\left(N - \tfrac12\right)$$
2. **ASN synchronization.** The EB carries the ASN and the timing reference, so this phase costs about one timeslot $T_s$.
3. **Join / RPL.** DIS → DIO → DAO in the shared minimal cell. Each exchange waits about one slotframe: $n_{join} L T_s$ with $n_{join} = 3$.
4. **Cell negotiation (6P).** Request + response: $n_{6P} L T_s$ with $n_{6P} = 2$.

$$\boxed{E[T_{unsync}] = T_{EB}\left(N - \tfrac12\right) + T_s + (n_{join} + n_{6P})\,L\,T_s}$$

A Monte Carlo simulation of the scan phase (200 000 trials, seed 1) agrees with the closed form within 0.2 %.

### Synchronized, pre-reserved (make-before-break) handoff

The controller keeps both networks ASN- and time-aligned (A3). It also pre-installs the node's TX/RX cells at the target parent before the switch, so phases 1–4 disappear. The node keeps using its old parent until the first pre-reserved cell at the new parent occurs, which is at most one slotframe away:
$$E[T_{MBB}] \approx \frac{L\,T_s}{2}, \qquad T_{MBB} \le L\,T_s \;(= 1.01\ \text{s for } L = 101)$$
No packets are lost during the transition, because the old path stays active until the new path is ready.

### Comparison ($L = 101$, $T_s = 10$ ms)

| $N$ | $T_{EB}$ | Scan (closed form) | Scan (MC) | $E[T_{unsync}]$ | MBB (worst) | Speed-up |
|-----|----------|--------------------|-----------|-----------------|-------------|----------|
| 4 | 1 s | 3.5 s | — | 8.56 s | 1.01 s | ≈ 8× |
| 4 | 16 s | 56.0 s | 56.06 s | 61.06 s | 1.01 s | ≈ 60× |
| 16 | 1 s | 15.5 s | 15.55 s | 20.56 s | 1.01 s | ≈ 20× |
| 16 | 16 s | 248.0 s | 248.46 s | 253.06 s | 1.01 s | ≈ 250× |

$T_{EB} = 16$ s is the Contiki-NG default (`TSCH_EB_PERIOD`), and $N = 4$ is its default hopping sequence (`TSCH_HOPPING_SEQUENCE_4_4`).

![A4 handoff](figures/a4_handoff_latency.png)

**Model limitations.** The real EB channel sequence is deterministic. When $L$ and $N$ are coprime, the EB channel cycles through all $N$ channels, so the scan time is bounded by $N \cdot T_{EB}$ rather than geometric. The expectation remains of the same order. Contiki-NG's scanner also rotates its listening channel every `TSCH_CHANNEL_SCAN_DURATION` (1 s), which yields the same $\Theta(N\,T_{EB})$ behavior. Contention and losses in shared cells increase $n_{join}$ and $n_{6P}$.
