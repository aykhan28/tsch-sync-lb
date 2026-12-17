# src/

Contiki-NG firmware (`TARGET=cooja`), built with `make TARGET=cooja` against `../third_party/contiki-ng`.

| File | Purpose |
|------|---------|
| `project-conf.h` | TSCH profile (channels, slotframe, EB/KA timing), PAN IDs, rates, handoff trigger |
| `sync-lb-common.{c,h}` | Run-time PAN filter (TSCH join/leave callbacks), shared helpers |
| `tsch-root.c` | R1/R2 TSCH coordinator + RPL root, `DATA_RX` / `ROOT_STAT` logging |
| `tsch-node.c` | Sensor: periodic UDP, `TELEM`, break-before-make handoff, subtree follow |
