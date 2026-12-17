# src/

Contiki-NG firmware (`TARGET=cooja`), built with `make TARGET=cooja` against `../third_party/contiki-ng`.
Behaviour is selected at build time with `DEFINES=` (see `project-conf.h`): `SYNC_LB_MODE` (0 baseline,
1 SDN-synchronized), `SYNC_LB_PARTITION` (channel-offset partitioning) and `SYNC_LB_REVERSE_TIME_S`
(application rate swap time, 0 = off).

| File | Purpose |
|------|---------|
| `project-conf.h` | TSCH profile (channels, slotframe, EB/KA timing), PAN IDs, rates, handoff trigger, Phase 3 modes and ports |
| `sync-lb-common.{c,h}` | Run-time PAN filter (TSCH join/leave callbacks), address helpers, shared-cell partitioning, dedicated cell install/remove, control/telemetry message formats |
| `tsch-root.c` | R1/R2 TSCH coordinator + RPL root: `DATA_RX`/`TELEM_RX`/`CTRL_ACK` logging, serial controller interface (`START`, `PROBE`, `LINK`, `UNLINK`, `SWITCH`) forwarded in-band over UDP |
| `tsch-node.c` | Sensor: periodic UDP, `TELEM`, baseline break-before-make handoff, controller-driven make-before-break switch at a target ASN, subtree follow, rate reversal |
