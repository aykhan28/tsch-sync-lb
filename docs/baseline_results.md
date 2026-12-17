# Baseline: Two Independent TSCH Networks and Break-Before-Make Handoff (B1, B2)

Reproduce:
```bash
./.venv/bin/python scenarios/topology.py          # regenerate the .csc from the coordinate table
./.venv/bin/python scenarios/run_baseline.py      # seeds 1 2 3 -> logs/baseline_seed<N>.log
./.venv/bin/python analysis/parse_baseline.py     # -> docs/baseline_results.json + figures
```
Raw per-seed values: [`baseline_results.json`](baseline_results.json).

## 1. Topology

![Baseline topology](figures/baseline_topology.png)

- **Motes:** 14 Cooja native motes (`TARGET=cooja`): 2 roots and 12 sensors.
- **Radio model:** UDGM Distance Loss with TX range **50 m**, interference range **100 m**, success ratio TX/RX = 1.0. These values are fixed in `scenarios/topology.py` for every experiment.
- **Start-up:** Cooja mote start-up delay is ≤ 1 s and depends on the seed.

| Mote ID | Role | Network | (x, y) m | Hop | Notes |
|---------|------|---------|----------|-----|-------|
| 13 | Root R1 | R1 | (0, 0) | 0 | TSCH coordinator, RPL root |
| 5, 9, 11 | Sensor | R1 | (40,0), (0,40), (0,−40) | 1 | |
| 7 | Sensor | R1 | (40, 40) | 2 | |
| **1** | Sensor | R1 | (80, 0) | 2 | border parent; only cross-network link 1–4 (40 m) |
| **3** | Sensor | R1 | (80, −40) | 3 | reachable only through node 1 |
| 14 | Root R2 | R2 | (200, 0) | 0 | TSCH coordinator, RPL root |
| 6, 10, 12 | Sensor | R2 | (160,0), (200,40), (200,−40) | 1 | |
| 8 | Sensor | R2 | (160, −40) | 2 | |
| **4** | Sensor | R2 | (120, 0) | 2 | border node, handed off R2 → R1 |
| **2** | Sensor | R2 | (120, 40) | 3 | reachable only through node 4 |

All links are exactly 40 m. Any pair not listed in `topology.links()` is ≥ 56.6 m apart and therefore out of TX range. The two roots are 200 m apart, so they are also outside each other's interference range.

**Load imbalance:** every R1 sensor sends 1 UDP packet / 30 s and every R2 sensor sends 1 packet / 10 s (3×). The rate belongs to the application, so it is kept after a handoff.

## 2. TSCH Profile (`src/project-conf.h`)

| Parameter | Default | Override |
|-----------|---------|----------|
| Hopping sequence | 4 channels (`TSCH_HOPPING_SEQUENCE_4_4`: 15, 25, 26, 20) | `SYNC_LB_N_CHANNELS=16` → `TSCH_HOPPING_SEQUENCE_16_16` |
| Schedule | 6TiSCH minimal, 1 shared cell, slotframe length **7** | `SYNC_LB_SLOTFRAME_LEN` |
| Timeslot | 10 ms (`tsch_timeslot_timing_us_10000`) | — |
| EB period | 4 s (also `TSCH_MAX_EB_PERIOD`) | `SYNC_LB_EB_PERIOD_S` |
| Keep-alive / max KA / desync threshold | 8 s / 15 s / 30 s | — |
| Routing | RPL-lite, non-storing mode | — |
| Energest | enabled | — |
| Handoff | node 4 at t = 450 s | `SYNC_LB_HANDOFF_NODE`, `SYNC_LB_HANDOFF_TIME_S` |

## 3. Network Isolation and Unsynchronized Start

**Separate PANs.** R1 uses PAN `0x5101` and R2 uses PAN `0x5102`. Both use the same hopping sequence, so their traffic interferes physically, as in a real co-located deployment.

**Run-time PAN filter.** Contiki-NG's built-in EB filter (`TSCH_JOIN_MY_PANID_ONLY`) compares against the compile-time constant `IEEE802154_PANID`. That constant cannot change at run time, because `frame802154.c` uses it in a static initializer. The stock filter is therefore disabled. A run-time filter is implemented instead in `TSCH_CALLBACK_JOINING_NETWORK` (`src/sync-lb-common.c`):
- An association is accepted only if the EB's PAN equals `sync_lb_target_pan`.
- Otherwise it is undone with `tsch_disassociate()` before slot operation starts, and scanning continues.

**Data-plane isolation** comes from the stock 802.15.4 framer, which drops frames whose destination PAN is another PAN.

**Roots.** Both roots run one firmware image, and their role is derived from the mote ID. A root calls `tsch_set_coordinator(1)` and then `NETSTACK_MAC.on()`. `turn_on()` runs `tsch_start_coordinator()` synchronously, which installs the compile-time PAN. The root then overrides the PAN with `frame802154_set_pan_id()` before its first EB, which `tsch_send_eb_process` sends no earlier than 100 ms later.

**Unsynchronized start (baseline).** R2 delays its coordinator start by 2000 + U[0, 3000) ms and starts at ASN 1 000 000 + U[0, 1000). The delay has ms granularity, so the slot boundaries are also offset by a random fraction of a slot. The PRNG is seeded from the seed-dependent boot time (`RTIMER_NOW()`) and the node ID. Measured R2 − R1 start offset: **3079 ± 394 ms**. R1 and R2 therefore have independent ASN and time references.

## 4. Baseline Handoff Procedure (break-before-make)

At t = 450 s, node 4 runs the following steps (logged as `HANDOFF_START`):
1. Sets the target PAN to R1 and calls `tsch_disassociate()`. TSCH resets and RPL performs a local repair.
2. Leaves the RPL DODAG with `rpl_dag_leave()`. `NETSTACK_ROUTING.leave_network()` is deliberately not used: in RPL-lite it maps to `rpl_dag_poison_and_leave()`, which keeps the old DODAG for `RPL_DELAY_BEFORE_LEAVING` (5 min) and meanwhile ignores DIOs of any other DODAG. A first trial measured a ~300 s rejoin because of this.
3. Scans the channels for an R1 EB (in practice from node 1), synchronizes to the R1 ASN, sends a DIS, receives a DIO, selects a parent and sends a DAO.
4. Logs `HANDOFF_DONE` once the RPL DAO-ACK makes the node reachable. Data delivery to R1 resumes after that.

**Subtree (node 2).** Node 2 is not informed. It loses synchronization once the TSCH desync threshold expires without hearing node 4. Every sensor follows the same orphan rule: after losing its network, it accepts an EB from its previous time source whatever that EB's PAN is (subtree follow). Node 2 therefore re-joins through node 4, now in R1, and logs `REJOIN_DONE`.

## 5. Results (3 seeds: 1, 2, 3; mean ± sample std)

Measurement windows (Cooja simulation time):
- Warm-up: 0–300 s. Network formation, measured as the last sensor's first delivery, took 77 / 134 / 248 s.
- Pre-handoff load: [300, 450) s.
- Post-handoff load: [750, 1200) s.
- PDR and latency: packets generated in [300, 1170) s.

Handoff times are measured from `HANDOFF_START`.

![Baseline metrics](figures/baseline_metrics.png)

| Metric | Node 4 (handoff) | Node 2 (subtree) |
|--------|------------------|------------------|
| Interruption until first packet delivered to R1 | **89.9 ± 46.7 s** | **111.4 ± 36.5 s** |
| RPL rejoin (reachable) | 84.3 ± 46.7 s | 105.1 ± 41.2 s |
| Desync detection (TSCH) | — | 29.5 ± 0.7 s |
| Packets lost during handoff | 8.7 ± 4.7 | 10.3 ± 3.5 |

| Metric | Value |
|--------|-------|
| Total packets lost during handoff (nodes 4 + 2) | 19.0 ± 8.2 |
| Delivered load R1 / R2, pre-handoff | 0.200 ± 0.000 / 0.600 ± 0.000 pkt/s |
| Delivered load R1 / R2, post-handoff | 0.400 ± 0.000 / 0.400 ± 0.000 pkt/s |
| Jain fairness index (2 roots), pre → post | **0.800 ± 0.000 → 1.000 ± 0.000** |
| PDR (all sensors, including handoff losses) | **97.27 ± 1.18 %** |
| End-to-end latency, mean / p95 | **230.8 ± 29.5 ms** / 762 ± 87 ms |
| Radio duty cycle (TX + RX), sensor mean | **4.70 ± 0.42 %** (TX ≈ 0.06 %) |

Per-seed interruption for node 4: 52.3 / 142.2 / 75.2 s.

**Observations**
- The handoff balances the delivered load. Moving two R2 sensors (0.1 pkt/s each) to R1 gives 0.4 / 0.4 pkt/s and a Jain index of 1.0. The price is ≈ 1.5–2 min of interruption and ≈ 19 lost packets per handoff event.
- The interruption is dominated by the RPL join, not by TSCH scanning:
  - TSCH re-association took ≈ 26 s in seed 1. The A4 model predicts $T_{EB}(N-\tfrac12)$ = 14 s mean for this profile.
  - DIS is sent every U[15, 45) s while the node is not joined (`RPL_DIS_INTERVAL` = 30 s).
  - DAO/DAO-ACK must then travel 3 hops over a single shared cell per 70 ms slotframe.
  - The large spread between seeds comes from the random scan channel and DIS timing.
- The subtree pays an extra ≈ 30 s (the desync threshold) before it can even start scanning. Its packets sent to node 4 in that period are lost.
- These values are the reference for Phase 3. A synchronized, pre-reserved (make-before-break) handoff should remove the scan, ASN-sync, DIS/DIO and desync phases.

## 6. Limitations

- Cooja native motes have ideal clocks, so the only inter-network misalignment is the start offset. There is no clock drift.
- Delivered load equals offered load except for losses, because the minimal schedule is far from saturation. The Jain index therefore reflects the traffic assignment more than congestion.
- Three seeds give wide confidence intervals for the interruption time. More seeds can be added with `run_baseline.py --seeds ...`.
